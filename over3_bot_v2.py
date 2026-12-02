import json
import threading
import time
import urllib.request
from collections import deque
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains

# --- STRATEGY CONFIGURATION ---
ENTRY_THRESHOLD = 12.5          # Digits 0 and 1 must both be BELOW this percentage
TARGET_ENTRY_DIGITS = [1]    # Valid entry digits to trade when conditions are met

PREV_DIGIT_MIN = 0              # The 2nd-to-last quote digit must be between
PREV_DIGIT_MAX = 9              # PREV_DIGIT_MIN and PREV_DIGIT_MAX (5 to 9)

# --- LEAST DIGIT SPREAD/DIFFERENCE FILTER ---
LEAST_PCT_DIFF_MIN = 0.1        # Minimum percentage difference between 1st least and 2nd least appearing digits

# --- MOST DIGIT CONFIGURATION & SPREAD FILTER ---
MOST_DIGIT_MIN = 0              # 1st and 2nd most appearing digits must be between
MOST_DIGIT_MAX = 9              # MOST_DIGIT_MIN and MOST_DIGIT_MAX (4 to 9)
MOST_PCT_DIFF_MIN = 0.1         # Minimum percentage difference between 1st and 2nd most appearing digits

# --- CHOP / STABILITY CONFIGURATION (read from the TradingView/chart tab) ---
CHOP_MIN = 42.0                 # CHOP must be between CHOP_MIN and CHOP_MAX (inclusive)
CHOP_MAX = 70.0

# --- CCI CONFIGURATION (read from the TradingView/chart tab) ---
USE_CCI = True                  # Set to False to ignore CCI completely
CCI_MIN = 50.0                  # CCI must be between CCI_MIN and CCI_MAX (inclusive)
CCI_MAX = 160.0                 # Adjust range as needed

# --- ADX CONFIGURATION (read from the TradingView/chart tab) ---
USE_ADX = True                  # Set to False to ignore ADX completely
ADX_MIN = 25.0                  # ADX must be between ADX_MIN and ADX_MAX (inclusive)
ADX_MAX = 50.0

# --- MACD HISTOGRAM CONFIGURATION (read from the TradingView/chart tab) ---
USE_MACD = True                 # Set to False to ignore MACD completely
MACD_MIN = 0.0                  # MACD histogram must be between MACD_MIN and MACD_MAX (inclusive)
MACD_MAX = 70.0

TV_CHECK_INTERVAL = 15.0        # Seconds between chart tab checks (CHOP + CCI + ADX + MACD read together)
TV_TAB_KEYWORDS = ["tradingview", "charts.deriv"]   # URL fragments that identify the chart tab

AUTO_TRADE = True               # Set to True to enable automatic button clicking
COOLDOWN_SECONDS = 10            # Pause between trade triggers
LOSS_HALT_SECONDS = 120          # Lockout duration after a losing trade

# Leave empty ("") to automatically click the main green Buy button,
# or set a word from the button text, e.g., "buy".
BUTTON_KEYWORD = ""
LOOP_DELAY = 0.1                # Fast check for incoming network packets

# --- CONTRACT CHECK / AUTO-SET (Over 3) ---
CHECK_CONTRACT = True            # Verify the contract is Over 3 before buying
AUTO_SET_CONTRACT = True         # If not Over 3, click Over then 3 automatically
REQUIRED_CONTRACT_TYPE = "DIGITOVER"   # What DTrader reports for Over
CONTRACT_BUTTON_LABEL = "Over"         # Text of the Over/Under toggle button to click
REQUIRED_BARRIER = "3"
SETUP_RETRY_SECONDS = 12.0       # Minimum gap between auto-set attempts
DEBUG_CLICKS = True              # Print what the auto-set clicks (turn off once it works)

# --- DIGIT STATS WINDOW ---
DIGIT_WINDOW = 1000              # Number of recent ticks used for the digit percentages (DTrader default)
MIN_HISTORY_TICKS = 100          # Don't trade until at least this many ticks are loaded
SYMBOL = ""                      # e.g. "R_10". Leave empty to lock onto the first symbol seen.
OPEN_CONTRACT_TIMEOUT = 15.0     # Stop waiting for a result after this many seconds

# Connect to active Chrome instance with performance logging enabled (required to sniff live WS ticks)
chrome_options = Options()
chrome_options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")
chrome_options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

try:
    driver = webdriver.Chrome(options=chrome_options)
    driver.set_script_timeout(20)
    print("[✓] Connected to live Chrome session.")
except Exception as e:
    print(f"[✗] Connection error: {e}")
    exit()

START_EPOCH = time.time()


# --- TAB MANAGEMENT ---
# Only one thread may drive the browser at a time, because tab switching affects every call.
driver_lock = threading.RLock()
tab_handles = {"dtrader": None, "tv": None}


def find_tabs(driver):
    """Finds the DTrader tab and chart tab via Chrome's debug endpoint (no tab switching, so nothing can hang)."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=3) as r:
            targets = json.loads(r.read().decode())
    except Exception as e:
        print(f"[!] Couldn't read the tab list: {e}")
        return False

    handles = driver.window_handles

    def handle_for(target_id):
        for h in handles:
            if target_id in h:
                return h
        return None

    for t in targets:
        if t.get("type") != "page":
            continue
        url = t.get("url", "").lower()
        h = handle_for(t.get("id", ""))
        if not h:
            continue
        if "dtrader" in url and not tab_handles["dtrader"]:
            tab_handles["dtrader"] = h
        elif any(k in url for k in TV_TAB_KEYWORDS) and not tab_handles["tv"]:
            tab_handles["tv"] = h

    if tab_handles["dtrader"]:
        driver.switch_to.window(tab_handles["dtrader"])
        return True
    return False


with driver_lock:
    found_dtrader = find_tabs(driver)

if found_dtrader:
    with driver_lock:
        print(f"[✓] Using tab: {driver.title} | {driver.current_url}")
else:
    print("[✗] Couldn't find the DTrader tab. Open it in the debug Chrome window first.")
    exit()

if tab_handles["tv"]:
    print("[✓] TradingView/chart tab found.")
else:
    print("[!] TradingView/chart tab NOT found. CHOP/CCI/ADX/MACD can't be read, so no trades will fire until it is open.")


# --- CHART TAB INDICATOR CHECK (CHOP + CCI + ADX + MACD) ---
tv_state = {
    "chop": None,
    "cci": None,
    "adx": None,
    "macd": None,
    "last_check": 0.0,
}

# Finds the legend row for an indicator (e.g. "CHOP 14 54.83", "CCI 20 −226.30" or "ADX 14 14 27.45").
# Special minus/dash characters (U+2212, U+2013, U+2014) are converted to a normal "-" first,
# so negative values keep their sign.
# It needs enough numbers after the indicator name to reach the value.
# `pref` is the preferred position of the value among those numbers:
#   CHOP / CCI have one period number  -> value is index 1
#   ADX has two (smoothing + DI length) -> value is index 2. A row with fewer numbers (e.g. just the
#   title "ADX 14 14") is skipped so the search climbs to the parent row that includes the value.
#   MACD "12 26 close 9 EMA EMA 64.33 419.99 355.65" -> numbers are 12, 26, 9, histogram, MACD, signal
#   so the histogram is index 3.
TV_INDICATORS_JS = """
function readIndicator(name, lo, hi, pref) {
    const re = new RegExp(name, 'i');
    let candidates = Array.from(document.querySelectorAll('div, span'))
        .filter(el => {
            const t = (el.innerText || '');
            return re.test(t) && t.length < 80;
        });
    candidates.sort((a, b) => a.innerText.length - b.innerText.length);
    for (const el of candidates) {
        let node = el;
        for (let i = 0; i < 5 && node; i++) {
            const t = (node.innerText || '').replace(/[\\u2212\\u2013\\u2014]/g, '-').replace(/\\s+/g, ' ').trim();
            if (t.length >= 80) break;
            const idx = t.toLowerCase().indexOf(name.toLowerCase());
            if (idx >= 0) {
                const nums = t.slice(idx).match(/-?\\d+(?:\\.\\d+)?/g);
                if (nums && nums.length > pref) {
                    const v = parseFloat(nums[pref]);
                    if (!isNaN(v) && v >= lo && v <= hi) return {v: v, t: t};
                }
            }
            node = node.parentElement;
        }
    }
    return null;
}
return {
    chop: readIndicator('chop', 0, 100, 1),
    cci: readIndicator('cci', -1000, 1000, 1),
    adx: readIndicator('adx', 0, 100, 2),
    macd: readIndicator('macd', -100000, 100000, 3)
};
"""


def needed_keys():
    keys = ["chop"]
    if USE_CCI:
        keys.append("cci")
    if USE_ADX:
        keys.append("adx")
    if USE_MACD:
        keys.append("macd")
    return keys


def scan_frames_for_indicators(driver, found, depth=0):
    """Reads indicators from the current document, then searches iframes until everything needed is found."""
    try:
        res = driver.execute_script(TV_INDICATORS_JS)
    except Exception:
        res = None
    if res:
        for k in ("chop", "cci", "adx", "macd"):
            if found.get(k) is None and res.get(k) is not None:
                found[k] = res[k]

    if all(found.get(k) is not None for k in needed_keys()) or depth >= 3:
        return

    try:
        frames = driver.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        return

    for frame in frames:
        try:
            driver.switch_to.frame(frame)
        except Exception:
            continue
        try:
            scan_frames_for_indicators(driver, found, depth + 1)
        finally:
            try:
                driver.switch_to.parent_frame()
            except Exception:
                pass
        if all(found.get(k) is not None for k in needed_keys()):
            return


def check_tradingview_tab(driver):
    """Switches to the chart tab, reads CHOP (and CCI/ADX/MACD), then switches back to DTrader."""
    if not tab_handles["tv"] or not tab_handles["dtrader"]:
        return None

    found = {"chop": None, "cci": None, "adx": None, "macd": None}
    with driver_lock:
        try:
            driver.switch_to.window(tab_handles["tv"])
            driver.switch_to.default_content()
            time.sleep(0.3)  # give the legend a moment to render
            scan_frames_for_indicators(driver, found)
        except Exception as e:
            print(f"\n[!] Chart tab check failed: {str(e)[:100]}")
        finally:
            try:
                driver.switch_to.default_content()
            except Exception:
                pass
            try:
                driver.switch_to.window(tab_handles["dtrader"])
                driver.switch_to.default_content()
            except Exception:
                pass
    return found


def refresh_indicators():
    """Refreshes CHOP, CCI, ADX and MACD from the chart tab every TV_CHECK_INTERVAL seconds."""
    now = time.time()
    if now - tv_state["last_check"] > TV_CHECK_INTERVAL:
        tv_state["last_check"] = now
        found = check_tradingview_tab(driver)
        if found is None:
            return

        parts = []
        if found.get("chop") is not None:
            tv_state["chop"] = float(found["chop"]["v"])
            parts.append(f"CHOP: {tv_state['chop']} ('{found['chop']['t']}')")
        else:
            print("\n[!] CHOP not found on chart tab (is the CHOP indicator on the chart?)")

        if USE_CCI:
            if found.get("cci") is not None:
                tv_state["cci"] = float(found["cci"]["v"])
                parts.append(f"CCI: {tv_state['cci']} ('{found['cci']['t']}')")
            else:
                print("\n[!] CCI not found on chart tab (add the CCI indicator to the chart via Indicators)")

        if USE_ADX:
            if found.get("adx") is not None:
                tv_state["adx"] = float(found["adx"]["v"])
                parts.append(f"ADX: {tv_state['adx']} ('{found['adx']['t']}')")
            else:
                print("\n[!] ADX not found on chart tab (add the ADX indicator to the chart via Indicators)")

        if USE_MACD:
            if found.get("macd") is not None:
                tv_state["macd"] = float(found["macd"]["v"])
                parts.append(f"MACD: {tv_state['macd']} ('{found['macd']['t']}')")
            else:
                print("\n[!] MACD not found on chart tab (add the MACD indicator to the chart via Indicators)")

        if parts:
            print("\n[TV] Updated from chart tab -> " + " | ".join(parts))


# --- LIVE TICK FEED & CONTRACT SNIFFER ---
tick_state = {
    "quote": None,
    "digit": None,
    "prev_digit": None,
    "time": 0,
    "count": 0,
    "status": "not started",
}

contract_state = {
    "contract_id": None,
    "status": "idle",        # idle, pending, open, won, lost
    "profit": 0.0,
    "total_wins": 0,
    "total_losses": 0,
    "net_profit": 0.0,
    "loss_cooldown_until": 0.0,  # Timestamp tracking the loss lockout
    "last_buy_time": 0.0,
}
settled_ids = set()

# --- DIGIT HISTORY (keeps trailing zeros: 1234.50 -> 0, not 5) ---
decimals_state = {"places": None, "seen": 0}
symbol_state = {"symbol": None, "last_epoch": 0}
seed_state = {"started": False, "done": False}
digit_history = deque(maxlen=DIGIT_WINDOW)   # items are (epoch, digit)
stats_lock = threading.Lock()


def get_last_digit(quote_val, pip_size=None):
    """Last digit of the quote INCLUDING trailing zeros (e.g. 1234.50 -> 0, not 5)."""
    if pip_size is not None:
        # Deriv sends pip_size with every tick (e.g. 2 for 1234.50) - this is the reliable source
        decimals_state["places"] = int(pip_size)
        places = decimals_state["places"]
    elif decimals_state["places"] is not None:
        places = decimals_state["places"]
    else:
        # Fallback: the most decimals we've ever seen for this symbol
        s = str(quote_val)
        seen = len(s.split(".")[1]) if "." in s else 0
        decimals_state["seen"] = max(decimals_state["seen"], seen)
        places = decimals_state["seen"]

    return int(f"{float(quote_val):.{places}f}"[-1])


def digit_stats():
    """Returns a list of 10 percentages (digit 0..9) or None if there isn't enough history yet."""
    with stats_lock:
        digits = [d for _, d in digit_history]
    n = len(digits)
    if n < MIN_HISTORY_TICKS:
        return None
    counts = [0] * 10
    for d in digits:
        counts[d] += 1
    return [c * 100.0 / n for c in counts]


# Opens its own websocket from inside the DTrader page (allowed by the page's own network rules)
# and downloads the last N ticks so the percentages are full straight away.
SEED_JS = """
const symbol = arguments[0];
const count = arguments[1];
const done = arguments[arguments.length - 1];
let finished = false;
const finish = (v) => { if (finished) return; finished = true; clearTimeout(timer); try { ws.close(); } catch (e) {} done(v); };
const ws = new WebSocket('wss://ws.derivws.com/websockets/v3?app_id=1089');
const timer = setTimeout(() => finish(null), 12000);
ws.onopen = () => ws.send(JSON.stringify({ticks_history: symbol, count: count, end: 'latest', style: 'ticks'}));
ws.onmessage = (m) => {
    let d = null;
    try { d = JSON.parse(m.data); } catch (e) {}
    if (d && d.history) finish({prices: d.history.prices, times: d.history.times, pip: d.pip_size});
    else finish(null);
};
ws.onerror = () => finish(null);
"""


def seed_history(driver, symbol):
    """Loads the last DIGIT_WINDOW ticks once, then merges them with ticks that arrived live meanwhile."""
    for attempt in range(1, 4):
        res = None
        try:
            with driver_lock:
                driver.switch_to.window(tab_handles["dtrader"])
                driver.switch_to.default_content()
                res = driver.execute_async_script(SEED_JS, symbol, DIGIT_WINDOW)
        except Exception as e:
            print(f"\n[!] History download attempt {attempt} failed: {str(e)[:100]}")

        if res and res.get("prices") and res.get("times"):
            pip = res.get("pip")
            hist = [(int(t), get_last_digit(p, pip)) for t, p in zip(res["times"], res["prices"])]
            with stats_lock:
                last_t = hist[-1][0] if hist else 0
                live = [x for x in digit_history if x[0] > last_t]
                digit_history.clear()
                digit_history.extend(hist)
                digit_history.extend(live)
            seed_state["done"] = True
            print(f"\n[✓] Loaded {len(hist)} ticks of history for {symbol}.")
            return
        time.sleep(5)
    print("\n[!] Couldn't download tick history; percentages will build up from live ticks only.")


# --- OVER 3 CONTRACT CHECK / AUTO-SET ---
proposal_state = {}              # latest proposal per contract type: {"DIGITOVER": {"barrier": "3", "time": ...}}
setup_state = {"last_attempt": 0.0}


def contract_is_over_3():
    """True if the contract DTrader is currently quoting is the required type + barrier."""
    if not CHECK_CONTRACT:
        return True, "contract check off"
    if not proposal_state:
        return False, "no contract proposal seen yet"
    newest = max(p["time"] for p in proposal_state.values())
    p = proposal_state.get(REQUIRED_CONTRACT_TYPE)
    if p is None or p["time"] < newest - 3:
        current = [k for k, v in proposal_state.items() if v["time"] >= newest - 3]
        return False, f"selected contract is {'/'.join(current)}, not {REQUIRED_CONTRACT_TYPE}"
    if p["barrier"] != str(REQUIRED_BARRIER):
        return False, f"barrier is {p['barrier']}, not {REQUIRED_BARRIER}"
    return True, f"{REQUIRED_CONTRACT_TYPE} {p['barrier']} confirmed"


# Finds the visible element whose text is exactly `label`.
# If `scope` is given (e.g. "Last digit prediction"), the element must sit inside a panel that contains that
# text (so "3" can't match chart axis numbers). Returns the clickable element (the Python side clicks it).
FIND_TEXT_JS = """
const label = arguments[0];
const scope = (arguments[1] || '').toLowerCase();
const visible = e => e.getClientRects().length > 0;
const ownText = e => Array.from(e.childNodes).filter(n => n.nodeType === 3)
    .map(n => n.textContent).join('').trim();
const all = Array.from(document.querySelectorAll('button, [role], label, input, div, span, p'));
let cands = all.filter(e => visible(e) &&
    (ownText(e) === label || ((e.innerText || '').trim() === label && e.children.length <= 1)));
if (scope) {
    cands = cands.filter(e => {
        let n = e.parentElement;
        for (let i = 0; i < 10 && n; i++, n = n.parentElement) {
            const t = (n.innerText || '').toLowerCase();
            if (t.length > 800) return false;
            if (t.includes(scope)) return true;
        }
        return false;
    });
}
if (!cands.length) return null;
const el = cands[0];
return el.closest('button, [role="button"], [role="tab"], [role="radio"], label') || el;
"""

# Debug helper: returns the HTML around the "Last digit prediction" header so we can see how the digits are built.
DUMP_JS = """
const scope = arguments[0].toLowerCase();
const hits = Array.from(document.querySelectorAll('*')).filter(e =>
    e.getClientRects().length > 0 && (e.innerText || '').toLowerCase().includes(scope) && (e.innerText || '').length < 800);
if (!hits.length) return 'header text not found on page';
let el = hits[hits.length - 1];
return (el.outerHTML || '').slice(0, 2500);
"""

DISPATCH_CLICK_JS = """
const el = arguments[0];
for (const t of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
    el.dispatchEvent(new MouseEvent(t, {bubbles: true, cancelable: true, view: window}));
}
"""

# Finds the Buy button (raw string because of the regex backslashes).
FIND_BUY_JS = r"""
const kw = (arguments[0] || '').toLowerCase();
const visible = e => e.getClientRects().length > 0;
const btns = Array.from(document.querySelectorAll('button')).filter(b => visible(b) && !b.disabled);
let pick = null;
if (kw) {
    pick = btns.find(b => (b.innerText || '').toLowerCase().includes(kw));
} else {
    pick = btns.find(b => /purchase/i.test(b.className) && /buy/i.test(b.innerText || ''))
        || btns.find(b => /^\s*buy/i.test(b.innerText || ''))
        || btns.find(b => /purchase/i.test(b.className));
}
return pick || null;
"""


def real_click(driver, el):
    """Clicks
