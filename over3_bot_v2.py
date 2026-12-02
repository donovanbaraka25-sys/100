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
    """Clicks like a real mouse (React buttons sometimes ignore a bare JS .click())."""
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
    except Exception:
        pass
    try:
        ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
        return True
    except Exception:
        pass
    try:
        el.click()
        return True
    except Exception:
        pass
    try:
        driver.execute_script(DISPATCH_CLICK_JS, el)
        return True
    except Exception:
        return False


_dump_state = {"done": False}


def click_by_text(driver, label, scope=None):
    try:
        el = driver.execute_script(FIND_TEXT_JS, label, scope)
    except Exception:
        el = None
    if el is None:
        if DEBUG_CLICKS:
            print(f"    [click] '{label}' not found" + (f" in '{scope}' panel" if scope else ""))
            if scope and not _dump_state["done"]:
                _dump_state["done"] = True
                try:
                    print("    [debug] HTML around the panel (send me this):")
                    print(driver.execute_script(DUMP_JS, scope))
                except Exception as ex:
                    print(f"    [debug] couldn't dump panel: {ex}")
        return False
    ok = real_click(driver, el)
    if DEBUG_CLICKS:
        try:
            print(f"    [click] '{label}' -> <{el.tag_name}> class='{(el.get_attribute('class') or '')[:60]}' {'ok' if ok else 'FAILED'}")
        except Exception:
            print(f"    [click] '{label}' {'ok' if ok else 'FAILED'}")
    return ok


def wait_for_over_3(since, timeout=4.0):
    """Waits for DTrader to send a NEW proposal that matches the required contract (listener thread fills proposal_state)."""
    end = time.time() + timeout
    while time.time() < end:
        p = proposal_state.get(REQUIRED_CONTRACT_TYPE)
        if p and p["time"] > since and p["barrier"] == str(REQUIRED_BARRIER):
            return True
        time.sleep(0.1)
    return False


def ensure_over_3(driver):
    """Clicks Over, waits for the digit grid, then clicks the barrier digit (retrying) until DTrader confirms."""
    t0 = time.time()
    with driver_lock:
        type_clicked = click_by_text(driver, CONTRACT_BUTTON_LABEL)
    if not type_clicked:
        return False, f"couldn't find the {CONTRACT_BUTTON_LABEL} button on the page"

    # Give DTrader time to redraw the digit grid after switching Over/Over.
    # (The waits are outside driver_lock so the listener thread can keep reading proposals.)
    time.sleep(1.0)
    if wait_for_over_3(t0, timeout=0.2):
        return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"

    other = "4" if str(REQUIRED_BARRIER) != "4" else "5"
    for attempt in range(1, 4):
        t1 = time.time()
        with driver_lock:
            if attempt == 2:
                # Bounce off another digit in case the barrier was already selected (a repeat click sends nothing new)
                click_by_text(driver, other, "Last digit prediction")
                time.sleep(0.5)
                t1 = time.time()
            digit_clicked = click_by_text(driver, str(REQUIRED_BARRIER), "Last digit prediction")
        if not digit_clicked:
            time.sleep(0.5)
            continue
        if wait_for_over_3(t1, timeout=2.5):
            return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"
    return False, f"clicked {CONTRACT_BUTTON_LABEL} but couldn't get digit {REQUIRED_BARRIER} confirmed by DTrader"


def click_buy(driver):
    """Clicks the Buy button on the DTrader tab."""
    with driver_lock:
        try:
            driver.switch_to.window(tab_handles["dtrader"])
            driver.switch_to.default_content()
            el = driver.execute_script(FIND_BUY_JS, BUTTON_KEYWORD)
        except Exception:
            el = None
        if el is None:
            return False
        return real_click(driver, el)


# --- WEBSOCKET MESSAGE HANDLERS ---
def handle_tick(tick):
    quote_val = tick.get("quote")
    if quote_val is None:
        return

    # Only follow one symbol (the chart tab may stream others)
    symbol = tick.get("symbol")
    locked = SYMBOL or symbol_state["symbol"]
    if locked and symbol and symbol != locked:
        return
    if not locked and symbol:
        symbol_state["symbol"] = symbol
        locked = symbol

    # The same tick can arrive from both tabs - count it once
    epoch = int(tick.get("epoch") or time.time())
    if epoch <= symbol_state["last_epoch"]:
        return
    symbol_state["last_epoch"] = epoch

    digit = get_last_digit(quote_val, tick.get("pip_size"))

    with stats_lock:
        digit_history.append((epoch, digit))

    tick_state["prev_digit"] = tick_state["digit"]   # shift BEFORE overwriting
    tick_state["digit"] = digit
    tick_state["quote"] = quote_val
    tick_state["time"] = time.time()
    tick_state["count"] += 1
    tick_state["status"] = "live"

    if locked and not seed_state["started"]:
        seed_state["started"] = True
        threading.Thread(target=seed_history, args=(driver, locked), daemon=True).start()


def handle_proposal(data):
    if not data.get("proposal"):
        return
    req = data.get("echo_req", {})
    ctype = req.get("contract_type")
    barrier = req.get("barrier")
    if ctype:
        proposal_state[ctype] = {"barrier": str(barrier) if barrier is not None else "", "time": time.time()}


def handle_buy(data):
    buy = data.get("buy")
    if not buy:
        return
    cid = buy.get("contract_id")
    if cid:
        contract_state["contract_id"] = cid
        contract_state["status"] = "open"
        contract_state["last_buy_time"] = time.time()


def handle_open_contract(data):
    poc = data.get("proposal_open_contract")
    if not poc:
        return
    cid = poc.get("contract_id")
    if poc.get("purchase_time", START_EPOCH) < START_EPOCH - 5:
        return  # an old contract from before the bot started

    sold = poc.get("is_sold") in (1, True) or poc.get("status") in ("won", "lost")
    if not sold:
        if cid and cid == contract_state["contract_id"]:
            contract_state["status"] = "open"
        return

    if cid in settled_ids:
        return
    settled_ids.add(cid)

    profit = float(poc.get("profit") or 0.0)
    status = poc.get("status")
    if status not in ("won", "lost"):
        status = "won" if profit > 0 else "lost"

    contract_state["status"] = status
    contract_state["profit"] = profit
    contract_state["net_profit"] += profit
    if status == "won":
        contract_state["total_wins"] += 1
    else:
        contract_state["total_losses"] += 1
        contract_state["loss_cooldown_until"] = time.time() + LOSS_HALT_SECONDS

    print(f"\n[TRADE] {status.upper()} {profit:+.2f} | W/L {contract_state['total_wins']}/{contract_state['total_losses']}"
          f" | Net {contract_state['net_profit']:+.2f}"
          + (f" | halting {LOSS_HALT_SECONDS}s" if status == "lost" else ""))


def process_payload(payload):
    if not any(k in payload for k in ('"tick"', '"proposal"', '"buy"', '"proposal_open_contract"')):
        return
    try:
        data = json.loads(payload)
    except Exception:
        return
    if not isinstance(data, dict):
        return

    msg_type = data.get("msg_type")
    if isinstance(data.get("tick"), dict) and msg_type in (None, "tick"):
        handle_tick(data["tick"])
    elif msg_type == "proposal":
        handle_proposal(data)
    elif msg_type == "buy":
        handle_buy(data)
    elif msg_type == "proposal_open_contract":
        handle_open_contract(data)


def start_performance_log_listener(driver):
    """Background thread that reads Chrome performance logs to capture live ticks and trade outcomes."""
    def run():
        tick_state["status"] = "listening to browser network"
        while True:
            try:
                with driver_lock:
                    logs = driver.get_log("performance")
                for entry in logs:
                    try:
                        message = json.loads(entry["message"])["message"]
                        if message["method"] == "Network.webSocketFrameReceived":
                            payload = message["params"]["response"].get("payloadData", "")
                            process_payload(payload)
                    except Exception:
                        continue
            except Exception as e:
                tick_state["status"] = f"log error: {str(e)[:60]}"
                time.sleep(1)
            time.sleep(0.05)

    threading.Thread(target=run, daemon=True).start()


# --- STRATEGY CHECK ---
def in_range(value, lo, hi):
    return value is not None and lo <= value <= hi


def evaluate(pcts, digit, prev_digit):
    """Returns (all_conditions_met, short reason of the first failed condition)."""
    if digit not in TARGET_ENTRY_DIGITS:
        return False, f"digit {digit} not an entry digit"
    if prev_digit is None or not (PREV_DIGIT_MIN <= prev_digit <= PREV_DIGIT_MAX):
        return False, f"prev digit {prev_digit} out of range"

    if not (pcts[0] < ENTRY_THRESHOLD and pcts[1] < ENTRY_THRESHOLD):
        return False, f"digits 0/1 not both < {ENTRY_THRESHOLD}% ({pcts[0]:.1f}/{pcts[1]:.1f})"

    least = sorted(range(10), key=lambda d: pcts[d])
    if pcts[least[1]] - pcts[least[0]] < LEAST_PCT_DIFF_MIN:
        return False, "least digits too close"

    most = sorted(range(10), key=lambda d: pcts[d], reverse=True)
    if not all(MOST_DIGIT_MIN <= d <= MOST_DIGIT_MAX for d in most[:2]):
        return False, f"top 2 digits {most[0]},{most[1]} out of range"
    if pcts[most[0]] - pcts[most[1]] < MOST_PCT_DIFF_MIN:
        return False, "top digits too close"

    if not in_range(tv_state["chop"], CHOP_MIN, CHOP_MAX):
        return False, f"CHOP {tv_state['chop']} out of range"
    if USE_CCI and not in_range(tv_state["cci"], CCI_MIN, CCI_MAX):
        return False, f"CCI {tv_state['cci']} out of range"
    if USE_ADX and not in_range(tv_state["adx"], ADX_MIN, ADX_MAX):
        return False, f"ADX {tv_state['adx']} out of range"
    if USE_MACD and not in_range(tv_state["macd"], MACD_MIN, MACD_MAX):
        return False, f"MACD {tv_state['macd']} out of range"

    return True, "all conditions met"


def contract_is_busy(now):
    if contract_state["status"] in ("pending", "open"):
        if now - contract_state["last_buy_time"] < OPEN_CONTRACT_TIMEOUT:
            return True
    return False


# --- MAIN LOOP ---
def main():
    start_performance_log_listener(driver)
    print("[…] Waiting for live ticks...")

    last_count = 0
    last_trade = 0.0

    while True:
        time.sleep(LOOP_DELAY)
        try:
            refresh_indicators()

            if tick_state["count"] == last_count:
                continue
            last_count = tick_state["count"]

            now = time.time()
            digit, prev_digit = tick_state["digit"], tick_state["prev_digit"]
            if now - tick_state["time"] > 3:
                continue  # stale tick, don't trade on it

            pcts = digit_stats()
            if pcts is None:
                print(f"\r[Syncing...] ticks loaded: {len(digit_history)}/{MIN_HISTORY_TICKS}   ", end="", flush=True)
                continue

            ok, why = evaluate(pcts, digit, prev_digit)
            pct_str = " ".join(f"{d}:{pcts[d]:.1f}" for d in range(10))
            print(f"\r[{digit} <- {prev_digit}] {pct_str} | {why}".ljust(150), end="", flush=True)
            if not ok:
                continue

            # --- all strategy conditions are met on this tick ---
            if not AUTO_TRADE:
                print("\n[SIGNAL] conditions met (AUTO_TRADE is off)")
                continue
            if now < contract_state["loss_cooldown_until"]:
                print(f"\n[SIGNAL] skipped, loss lockout {contract_state['loss_cooldown_until'] - now:.0f}s left")
                continue
            if now - last_trade < COOLDOWN_SECONDS:
                continue
            if contract_is_busy(now):
                continue

            # Make sure DTrader is on Over 3 before buying
            good, reason = contract_is_over_3()
            if not good:
                print(f"\n[!] {reason}")
                if AUTO_SET_CONTRACT and now - setup_state["last_attempt"] > SETUP_RETRY_SECONDS:
                    setup_state["last_attempt"] = now
                    done, msg = ensure_over_3(driver)
                    print(f"[SETUP] {msg}")
                # Don't buy on this (now old) tick - the next qualifying tick will trade
                continue

            if click_buy(driver):
                last_trade = time.time()
                contract_state["status"] = "pending"
                contract_state["last_buy_time"] = last_trade
                print(f"\n[BUY] clicked Buy on digit {digit} (prev {prev_digit}) | {reason}")
            else:
                print("\n[!] Couldn't find the Buy button")

        except KeyboardInterrupt:
            raise
        except Exception as e:
            print(f"\n[!] Loop error: {str(e)[:120]}")
            time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[✓] Stopped.")
