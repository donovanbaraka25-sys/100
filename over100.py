import json
import threading
import time
import urllib.request
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains

# --- STRATEGY CONFIGURATION ---
ENTRY_THRESHOLD = 10.9          # Digits 0 and 1 must both be BELOW this percentage
TARGET_ENTRY_DIGITS = [0, 1, 2]    # Valid entry digits to trade when conditions are met

PREV_DIGIT_MIN = 5              # The previous tick's last digit must be between
PREV_DIGIT_MAX = 9              # PREV_DIGIT_MIN and PREV_DIGIT_MAX (5 to 9)

# --- LEAST DIGIT PERCENTAGE FILTER ---
LEAST_PCT_MAX = 8.9             # The least appearing digit must be STRICTLY BELOW this percentage

# --- LEAST DIGIT SPREAD/DIFFERENCE FILTER ---
LEAST_PCT_DIFF_MIN = 0.0        # Minimum percentage difference between 1st least and 2nd least appearing digits

# --- DIGIT SUM STABILITY FILTER ---
# Adds the percentages of SUM_DIGITS and compares with the total SUM_LOOKBACK ticks earlier.
# Change = total now - total then. Positive = losing digits gaining share, negative = losing share.
# Trades only when the change is below SUM_MAX_CHANGE and not lower than SUM_MIN_CHANGE.
SUM_LOOKBACK = 10                # how many ticks back to compare with
USE_SUM_FILTER = True
SUM_DIGITS = [0, 1, 2, 3]       # the digits that lose on Over 3
SUM_MAX_CHANGE = 0.10            # change must be BELOW this (so +0.1 or more is blocked)
SUM_MIN_CHANGE = -20.0          # and not below this (falls down to -20 are allowed)

# --- MOST DIGIT CONFIGURATION (only the single most appearing digit is checked) ---
MOST_DIGIT_MIN = 4              # The most appearing digit must be between
MOST_DIGIT_MAX = 9              # MOST_DIGIT_MIN and MOST_DIGIT_MAX

# --- CHOP / STABILITY CONFIGURATION (read from the TradingView/chart tab) ---
CHOP_MIN = 48.0                 # CHOP must be between CHOP_MIN and CHOP_MAX (inclusive)
CHOP_MAX = 54.0

# --- CHOP TREND RULE: only trade when CHOP is rising or flat (not falling) ---
# Compares the newest CHOP reading with the previous one (one chart check apart, see TV_CHECK_INTERVAL).
# Flat = change within +/- CHOP_FLAT_TOLERANCE. Falling = dropped by MORE than the tolerance -> no trade.
USE_CHOP_TREND = True           # Set to False to ignore the CHOP trend completely
CHOP_FLAT_TOLERANCE = 0.3       # Points of CHOP movement still counted as "flat" (0.0 = must be strictly rising or exactly equal)

# --- HOURLY CHOP FILTER (read from a SECOND chart tab set to the 1h timeframe) ---
USE_HOURLY_CHOP = True
HOURLY_CHOP_MIN = 47.0          # 1h CHOP must be between these (inclusive)
HOURLY_CHOP_MAX = 55.0
HOURLY_INTERVAL_LABELS = ["1h", "1H", "60"]   # how the 1h timeframe shows in the chart title
HOURLY_CHECK_INTERVAL = 60.0    # seconds between hourly chart reads
HOURLY_MAX_AGE_SECONDS = 150.0  # an older reading counts as unknown (no trade)

# --- CCI CONFIGURATION (read from the TradingView/chart tab) ---
USE_CCI = True                  # Set to False to ignore CCI completely
CCI_MIN = 40.0                  # CCI must be between CCI_MIN and CCI_MAX (inclusive)
CCI_MAX = 160.0                 # Adjust range as needed

# --- ADX CONFIGURATION (read from the TradingView/chart tab) ---
USE_ADX = True                  # Set to False to ignore ADX completely
ADX_MIN = 15.0                  # ADX must be between ADX_MIN and ADX_MAX (inclusive)
ADX_MAX = 60.0

# --- ADX TREND RULE: only trade when ADX is rising or flat (not falling) ---
# Compares the newest ADX reading with the previous one (one chart check apart, see TV_CHECK_INTERVAL).
# Flat = change within +/- ADX_FLAT_TOLERANCE. Falling = dropped by MORE than the tolerance -> no trade.
USE_ADX_TREND = True            # Set to False to ignore the ADX trend completely (only used when USE_ADX is True)
ADX_FLAT_TOLERANCE = 0.3        # Points of ADX movement still counted as "flat" (0.0 = must be strictly rising or exactly equal)

# --- MACD HISTOGRAM CONFIGURATION (read from the TradingView/chart tab) ---
USE_MACD = True                 # Set to False to ignore MACD completely
MACD_MIN = 0.0                  # MACD histogram must be between MACD_MIN and MACD_MAX (inclusive)
MACD_MAX = 300.7

# --- ATR CONFIGURATION (read from the TradingView/chart tab) ---
USE_ATR = True                  # Set to False to ignore ATR completely
ATR_MIN = 0.0                   # ATR must be between ATR_MIN and ATR_MAX (inclusive)
ATR_MAX = 600.2

# --- CANDLE COLOR FILTER (read from the chart tab's O/H/L/C legend) ---
# Red candle = latest candle's Close is BELOW its Open. Green (or flat) candle = no trade.
USE_CANDLE_COLOR = True
CANDLE_REQUIRED_COLOR = "green"      # only trade when the latest candle is this color ("red" or "green")
CANDLE_MAX_AGE_SECONDS = 30.0      # if the chart reading is older than this, the color counts as unknown (no trade)

TV_CHECK_INTERVAL = 15.0        # Seconds between chart tab checks (CHOP + CCI + ADX + MACD read together)
TV_TAB_KEYWORDS = ["tradingview", "charts.deriv"]   # URL fragments that identify the chart tab

AUTO_TRADE = True               # Set to True to enable automatic button clicking
COOLDOWN_SECONDS = 10            # Pause between trade triggers
LOSS_HALT_SECONDS = 10          # Lockout duration after a losing trade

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

# Connect to active Chrome instance with performance logging enabled (required to sniff live WS ticks)
chrome_options = Options()
chrome_options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")
chrome_options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

try:
    driver = webdriver.Chrome(options=chrome_options)
    print("[✓] Connected to live Chrome session.")
except Exception as e:
    print(f"[✗] Connection error: {e}")
    exit()


# --- TAB MANAGEMENT ---
# Only one thread may drive the browser at a time, because tab switching affects every call.
driver_lock = threading.RLock()
tab_handles = {"dtrader": None, "tv": None, "tv_hour": None}
chart_tabs = []          # every open chart tab; sorted into 1m and 1h by classify_chart_tabs()


def find_tabs(driver):
    """Finds the DTrader tab and chart tab via Chrome's debug endpoint (no tab switching, so nothing can hang)."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:9222/json", timeout=3) as r:
            targets = json.loads(r.read().decode())
    except Exception as e:
        print(f"[!] Couldn't read the tab list: {e}")
        return False

    handles = driver.window_handles
    chart_tabs.clear()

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
        elif any(k in url for k in TV_TAB_KEYWORDS):
            chart_tabs.append(h)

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


# --- CHART TAB INDICATOR CHECK (CHOP + CCI + ADX + MACD) ---
tv_state = {
    "chop": None,
    "chop_prev": None,       # previous CHOP reading (for the trend rule)
    "chop_change": None,     # newest CHOP minus previous CHOP (None until two readings exist)
    "cci": None,
    "adx": None,
    "adx_prev": None,        # previous ADX reading (for the trend rule)
    "adx_change": None,      # newest ADX minus previous ADX (None until two readings exist)
    "macd": None,
    "atr": None,
    "candle": None,          # "red", "green" or "flat" (latest candle: Close vs Open)
    "candle_open": None,
    "candle_close": None,
    "candle_time": 0.0,      # when the candle color was last read
    "last_check": 0.0,
    "chop_1h": None,         # hourly CHOP from the 1h chart tab
    "chop_1h_time": 0.0,     # when it was last read
    "last_hour_check": 0.0,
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
function readCandle() {
    const re = /\\bO\\s*(-?\\d+(?:\\.\\d+)?)\\s*H\\s*(-?\\d+(?:\\.\\d+)?)\\s*L\\s*(-?\\d+(?:\\.\\d+)?)\\s*C\\s*(-?\\d+(?:\\.\\d+)?)/;
    const clean = t => (t || '').replace(/[\\u2212\\u2013\\u2014]/g, '-').replace(/(\\d),(?=\\d{3})/g, '$1').replace(/\\s+/g, ' ').trim();
    let candidates = Array.from(document.querySelectorAll('div, span'))
        .filter(el => {
            const t = clean(el.innerText);
            return t.length < 250 && re.test(t);
        });
    candidates.sort((a, b) => clean(a.innerText).length - clean(b.innerText).length);
    if (!candidates.length) return null;
    const t = clean(candidates[0].innerText);
    const m = t.match(re);
    const o = parseFloat(m[1]);
    const c = parseFloat(m[4]);
    if (isNaN(o) || isNaN(c)) return null;
    return {o: o, c: c, color: (c < o ? 'red' : (c > o ? 'green' : 'flat')), t: t};
}
return {
    candle: readCandle(),
    chop: readIndicator('chop', 0, 100, 1),
    cci: readIndicator('cci', -1000, 1000, 1),
    adx: readIndicator('adx', 0, 100, 2),
    macd: readIndicator('macd', -100000, 100000, 3),
    atr: readIndicator('atr', 0, 100000, 1)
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
    if USE_ATR:
        keys.append("atr")
    if USE_CANDLE_COLOR:
        keys.append("candle")
    return keys


def scan_frames_for_indicators(driver, found, depth=0):
    """Reads indicators from the current document, then searches iframes until everything needed is found."""
    try:
        res = driver.execute_script(TV_INDICATORS_JS)
    except Exception:
        res = None
    if res:
        for k in ("chop", "cci", "adx", "macd", "atr", "candle"):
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

    found = {"chop": None, "cci": None, "adx": None, "macd": None, "atr": None, "candle": None}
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


# Reads the timeframe from the chart title, e.g. "Volatility 25 Index · 1h ·" -> "1h" (1 minute shows as "1").
CHART_INTERVAL_JS = """
const t = (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ');
const m = t.match(/Index\\s*[\\u00b7\\u2022\\u2219\\u22c5]?\\s*(\\d+[smhHDWM]?)(?![\\d.,A-Za-z])/);
return m ? m[1] : null;
"""


def search_frames(drv, script, pick, depth=0):
    """Runs a script in the current document and its iframes; returns the first value pick() accepts."""
    try:
        value = pick(drv.execute_script(script))
    except Exception:
        value = None
    if value is not None or depth >= 3:
        return value
    try:
        frames = drv.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        return None
    for frame in frames:
        try:
            drv.switch_to.frame(frame)
        except Exception:
            continue
        try:
            value = search_frames(drv, script, pick, depth + 1)
        finally:
            try:
                drv.switch_to.parent_frame()
            except Exception:
                pass
        if value is not None:
            return value
    return None


def classify_chart_tabs(drv):
    """Works out which open chart tab is the 1h one and which is the short-timeframe one."""
    tab_handles["tv"] = tab_handles["tv_hour"] = None
    unread = []
    with driver_lock:
        try:
            for h in chart_tabs:
                try:
                    drv.switch_to.window(h)
                    time.sleep(0.3)
                    interval = search_frames(drv, CHART_INTERVAL_JS, lambda r: r)
                except Exception:
                    continue
                if interval is None:
                    unread.append(h)
                elif interval in HOURLY_INTERVAL_LABELS:
                    tab_handles["tv_hour"] = tab_handles["tv_hour"] or h
                else:
                    tab_handles["tv"] = tab_handles["tv"] or h
        finally:
            drv.switch_to.window(tab_handles["dtrader"])
    # If only one chart tab is unaccounted for, it is the short-timeframe one
    if not tab_handles["tv"] and len(unread) == 1:
        tab_handles["tv"] = unread[0]


def refresh_hourly_chop():
    """Reads CHOP from the 1h chart tab every HOURLY_CHECK_INTERVAL seconds."""
    if not USE_HOURLY_CHOP or not tab_handles["tv_hour"]:
        return
    now = time.time()
    if now - tv_state["last_hour_check"] <= HOURLY_CHECK_INTERVAL:
        return
    tv_state["last_hour_check"] = now
    interval, reading = None, None
    with driver_lock:
        try:
            driver.switch_to.window(tab_handles["tv_hour"])
            time.sleep(0.3)
            interval = search_frames(driver, CHART_INTERVAL_JS, lambda r: r)
            reading = search_frames(driver, TV_INDICATORS_JS, lambda r: r.get("chop") if r else None)
        except Exception as e:
            print(f"\n[!] Hourly chart check failed: {str(e)[:100]}")
        finally:
            try:
                driver.switch_to.window(tab_handles["dtrader"])
                driver.switch_to.default_content()
            except Exception:
                pass
    if interval in HOURLY_INTERVAL_LABELS and reading is not None:
        tv_state["chop_1h"] = float(reading["v"])
        tv_state["chop_1h_time"] = time.time()
        print(f"\n[TV 1h] CHOP: {tv_state['chop_1h']} ('{reading['t']}')")
    else:
        tv_state["chop_1h"] = None
        print(f"\n[!] Hourly CHOP not read (timeframe seen: {interval}; the tab must be on 1h with CHOP added)")


classify_chart_tabs(driver)
print("[✓] Short-timeframe chart tab found." if tab_handles["tv"] else
      "[!] Short-timeframe chart tab NOT found, so no trades will fire.")
if USE_HOURLY_CHOP:
    print("[✓] 1h chart tab found." if tab_handles["tv_hour"] else
          "[!] 1h chart tab NOT found. Open a second chart on 1h with CHOP, then restart. No trades until then.")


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
            new_chop = float(found["chop"]["v"])
            if tv_state["chop"] is not None:
                tv_state["chop_prev"] = tv_state["chop"]
                tv_state["chop_change"] = round(new_chop - tv_state["chop"], 2)
            tv_state["chop"] = new_chop
            trend_txt = "" if tv_state["chop_change"] is None else f", change {tv_state['chop_change']:+.2f}"
            parts.append(f"CHOP: {tv_state['chop']}{trend_txt} ('{found['chop']['t']}')")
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
                new_adx = float(found["adx"]["v"])
                if tv_state["adx"] is not None:
                    tv_state["adx_prev"] = tv_state["adx"]
                    tv_state["adx_change"] = round(new_adx - tv_state["adx"], 2)
                tv_state["adx"] = new_adx
                adx_trend_txt = "" if tv_state["adx_change"] is None else f", change {tv_state['adx_change']:+.2f}"
                parts.append(f"ADX: {tv_state['adx']}{adx_trend_txt} ('{found['adx']['t']}')")
            else:
                print("\n[!] ADX not found on chart tab (add the ADX indicator to the chart via Indicators)")

        if USE_MACD:
            if found.get("macd") is not None:
                tv_state["macd"] = float(found["macd"]["v"])
                parts.append(f"MACD: {tv_state['macd']} ('{found['macd']['t']}')")
            else:
                print("\n[!] MACD not found on chart tab (add the MACD indicator to the chart via Indicators)")

        if USE_ATR:
            if found.get("atr") is not None:
                tv_state["atr"] = float(found["atr"]["v"])
                parts.append(f"ATR: {tv_state['atr']} ('{found['atr']['t']}')")
            else:
                print("\n[!] ATR not found on chart tab (add the ATR indicator to the chart via Indicators)")

        if USE_CANDLE_COLOR:
            if found.get("candle") is not None:
                tv_state["candle"] = found["candle"]["color"]
                tv_state["candle_open"] = found["candle"]["o"]
                tv_state["candle_close"] = found["candle"]["c"]
                tv_state["candle_time"] = time.time()
                parts.append(f"CANDLE: {tv_state['candle']} (O {tv_state['candle_open']} -> C {tv_state['candle_close']})")
            else:
                print("\n[!] CANDLE not found on chart tab (the O/H/L/C values must be visible in the chart legend)")

        if parts:
            print("\n[TV] Updated from chart tab -> " + " | ".join(parts))


# --- LIVE TICK FEED & CONTRACT SNIFFER ---
tick_state = {
    "quote": None,
    "digit": None,
    "prev_digit": None,
    "epoch": None,
    "time": 0,
    "count": 0,
    "status": "not started",
}

# --- ZERO-DIGIT FIX: keep trailing zeros in the spot price (3068.080 must end in 0, not 8) ---
decimals_state = {"places": None, "seen": 0}


def format_quote(quote_val, pip_size=None):
    """Returns the quote as text with the symbol's real number of decimals (keeps trailing zeros)."""
    if pip_size is not None:
        decimals_state["places"] = int(pip_size)      # Deriv sends this with every tick (3 for R_25)
        places = decimals_state["places"]
    elif decimals_state["places"] is not None:
        places = decimals_state["places"]
    else:
        s = str(quote_val)
        seen = len(s.split(".")[1]) if "." in s else 0
        decimals_state["seen"] = max(decimals_state["seen"], seen)
        places = decimals_state["seen"]
    return f"{float(quote_val):.{places}f}"


contract_state = {
    "contract_id": None,
    "status": "idle",        # idle, open, won, lost
    "profit": 0.0,
    "total_wins": 0,
    "total_losses": 0,
    "net_profit": 0.0,
    "loss_cooldown_until": 0.0  # Timestamp tracking the loss lockout
}

# --- OVER 3 CONTRACT CHECK / AUTO-SET ---
proposal_state = {}              # latest proposal per contract type: {"DIGITOVER": {"barrier": "3", "time": ...}}
setup_state = {"last_attempt": 0.0, "running": False}
setup_state_lock = threading.Lock()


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
const label = (arguments[0] || '').trim();
const scope = (arguments[1] || '').trim().toLowerCase();
const visible = e => !!e && e.getClientRects().length > 0;
const norm = e => (e.innerText || e.textContent || '').replace(/\\s+/g, ' ').trim();
const clickableSelector = 'button, [role="button"], [role="tab"], [role="radio"], label';

function inScope(el) {
    if (!scope) return true;
    let node = el;
    for (let i = 0; i < 12 && node; i++, node = node.parentElement) {
        const text = norm(node).toLowerCase();
        if (text.length > 800) return false;
        if (text.includes(scope)) return true;
    }
    return false;
}

// Prefer actual controls with an exact visible label; this avoids clicking a
// chart/statistic that happens to contain the same digit or word.
let controls = Array.from(document.querySelectorAll(clickableSelector))
    .filter(el => visible(el) && norm(el) === label && inScope(el));
if (controls.length) {
    controls.sort((a, b) => norm(a).length - norm(b).length);
    return controls[0];
}

// Fallback for custom React controls whose clickable wrapper has no semantic role.
const leaves = Array.from(document.querySelectorAll('div, span, p'))
    .filter(el => visible(el) && norm(el) === label && inScope(el));
if (!leaves.length) return null;
const el = leaves[0];
return el.closest(clickableSelector) || el;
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

    # Do not hold driver_lock while the page redraws or proposals arrive.
    if wait_for_over_3(t0, timeout=0.8):
        return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"

    other = "4" if str(REQUIRED_BARRIER) != "4" else "5"
    for attempt in range(1, 4):
        t1 = time.time()
        if attempt == 2:
            # Bounce off another digit in case the barrier was already selected
            # (a repeat click may not send a fresh proposal).
            with driver_lock:
                click_by_text(driver, other, "Last digit prediction")
            time.sleep(0.2)
            t1 = time.time()
        with driver_lock:
            digit_clicked = click_by_text(driver, str(REQUIRED_BARRIER), "Last digit prediction")
        if not digit_clicked:
            time.sleep(0.5)
            continue
        if wait_for_over_3(t1, timeout=1.0):
            return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"
    return False, f"clicked {CONTRACT_BUTTON_LABEL} but couldn't get digit {REQUIRED_BARRIER} confirmed by DTrader"


def schedule_over_3_setup(driver):
    """Run the slow contract UI setup outside the tick-processing loop."""
    now = time.time()
    with setup_state_lock:
        if setup_state["running"]:
            return False
        if now - setup_state["last_attempt"] <= SETUP_RETRY_SECONDS:
            return False
        setup_state["last_attempt"] = now
        setup_state["running"] = True

    def run_setup():
        try:
            ok, message = ensure_over_3(driver)
            print(f"\n[⚙] Setting contract to Over {REQUIRED_BARRIER}: {'✓' if ok else '✗'} {message}")
        except Exception as exc:
            print(f"\n[⚙] Contract setup failed: {str(exc)[:120]}")
        finally:
            with setup_state_lock:
                setup_state["running"] = False

    threading.Thread(target=run_setup, daemon=True).start()
    return True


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

                            # 1. Parse Ticks & Quotes
                            if "quote" in payload or "tick" in payload:
                                data = json.loads(payload)
                                tick_data = None
                                if "tick" in data:
                                    tick_data = data["tick"]
                                elif data.get("msg_type") == "tick":
                                    tick_data = data["tick"]

                                if tick_data:
                                    quote_val = tick_data.get("quote")
                                    epoch = tick_data.get("epoch")
                                    # Skip a tick that was already processed (duplicate frame in the log)
                                    if quote_val is not None and epoch != tick_state.get("epoch"):
                                        quote_str = format_quote(quote_val, tick_data.get("pip_size"))
                                        digits_only = quote_str.replace(".", "").replace("-", "")
                                        if len(digits_only) >= 1:
                                            digit = int(digits_only[-1])
                                            # Previous digit = last digit of the PREVIOUS tick's spot price
                                            # (None until the second tick arrives)
                                            prev_digit = tick_state["digit"]
                                            tick_state.update(
                                                prev_digit=prev_digit,
                                                quote=quote_str,
                                                digit=digit,
                                                epoch=epoch,
                                                time=time.time(),
                                                count=tick_state["count"] + 1,
                                                status="streaming",
                                            )

                            # 2. Parse Contract Results (Win / Loss Detection + Halt)
                            if "proposal_open_contract" in payload or "buy" in payload:
                                data = json.loads(payload)
                                msg_type = data.get("msg_type")

                                # Capture buy confirmation
                                if msg_type == "buy":
                                    buy_info = data.get("buy", {})
                                    c_id = buy_info.get("contract_id")
                                    if c_id:
                                        contract_state["contract_id"] = c_id
                                        contract_state["status"] = "open"
                                        print(f"\n[+] Contract Purchased | ID: {c_id}")

                                # Capture final contract settlement updates
                                elif msg_type == "proposal_open_contract":
                                    poc = data.get("proposal_open_contract", {})
                                    if poc.get("is_sold") == 1:  # Contract settled
                                        profit = float(poc.get("profit", 0.0))
                                        contract_state["profit"] = profit
                                        contract_state["net_profit"] += profit

                                        if profit < 0:
                                            contract_state["status"] = "lost"
                                            contract_state["total_losses"] += 1
                                            contract_state["loss_cooldown_until"] = time.time() + LOSS_HALT_SECONDS
                                            print(f"\n[✗] TRADE RESULT: LOSS ❌ | Profit: {profit:.2f} | Net P/L: {contract_state['net_profit']:.2f}")
                                            print(f"[!] HALTING TRADING FOR {LOSS_HALT_SECONDS} SECONDS DUE TO LOSS.")
                                        else:
                                            contract_state["status"] = "won"
                                            contract_state["total_wins"] += 1
                                            print(f"\n[✓] TRADE RESULT: WIN ✅ | Profit: +{profit:.2f} | Net P/L: {contract_state['net_profit']:.2f}")

                            # 3. Track the contract type + barrier DTrader is currently quoting
                            if '"proposal"' in payload and "echo_req" in payload:
                                data = json.loads(payload)
                                if data.get("msg_type") == "proposal":
                                    echo = data.get("echo_req", {})
                                    c_type = echo.get("contract_type")
                                    if c_type:
                                        proposal_state[c_type] = {
                                            "barrier": str(echo.get("barrier", "")),
                                            "time": time.time(),
                                        }

                    except Exception:
                        pass
            except Exception as e:
                tick_state["status"] = f"log error: {str(e)[:50]}"
            time.sleep(0.05)

    threading.Thread(target=run, daemon=True).start()


def extract_all_digit_percentages(driver):
    """Pulls all 10 digit percentages from the DTrader DOM stats table."""
    js_code = """
    let allNodes = Array.from(document.querySelectorAll('*'));
    let pctNodes = allNodes.filter(el => {
        let text = el.innerText ? el.innerText.trim() : '';
        return /^\\d+(\\.\\d+)?%$/.test(text) && el.children.length === 0;
    });
    return pctNodes.map(el => el.innerText.trim());
    """
    try:
        raw_results = driver.execute_script(js_code)
        cleaned = [float(val.replace("%", "").strip()) for val in raw_results]
        if len(cleaned) >= 10:
            digit_stats = cleaned[-10:]
            return {d: digit_stats[d] for d in range(10)}, "ok"
        return None, f"Found only {len(cleaned)} percentage nodes (need 10). Make sure the stats panel is open."
    except Exception as e:
        return None, f"JS error: {str(e)[:100]}"


def list_purchase_buttons(driver):
    """Find purchase buttons in one browser-side scan instead of many WebDriver calls."""
    js = """
    const keyword = (arguments[0] || '').toLowerCase();
    const visible = el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 &&
               s.display !== 'none' && s.visibility !== 'hidden';
    };
    const buttons = Array.from(document.querySelectorAll('button')).filter(visible);
    const matches = buttons.filter(el => {
        const id = el.id || '';
        const cls = typeof el.className === 'string' ? el.className : '';
        const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const lower = text.toLowerCase();
        const purchase = id.toLowerCase().includes('purchase') ||
            cls.toLowerCase().includes('btn-purchase') ||
            lower.startsWith('buy') || lower.includes('payout');
        const label = `id='${id}' text='${text}'`;
        return purchase && (!keyword || label.toLowerCase().includes(keyword));
    });
    if (!matches.length) return {status: 'missing'};

    const el = matches.find(button =>
        !button.disabled && button.getAttribute('disabled') === null &&
        button.getAttribute('aria-disabled') !== 'true'
    ) || matches[0];
    const id = el.id || '';
    const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
    const enabled = !el.disabled && el.getAttribute('disabled') === null &&
        el.getAttribute('aria-disabled') !== 'true';
    return {
        status: 'found',
        element: el,
        label: `id='${id}' text='${text}'`,
        enabled: enabled
    };
    """
    result = driver.execute_script(js, BUTTON_KEYWORD)
    if not result or result.get("status") != "found":
        return []
    return [(result["element"], result["label"], result["enabled"])]


def execute_trade_click(driver):
    """Clicks the Buy purchase button."""
    try:
        buttons = list_purchase_buttons(driver)
    except Exception as exc:
        return False, f"Buy-button lookup failed: {str(exc)[:100]}"
    if not buttons:
        return False, "No Buy purchase buttons found on the page"

    if BUTTON_KEYWORD:
        kw = BUTTON_KEYWORD.lower()
        buttons = [b for b in buttons if kw in b[1].lower()]
        if not buttons:
            return False, f"No purchase button matches keyword '{BUTTON_KEYWORD}'"

    enabled = [b for b in buttons if b[2]]
    if not enabled:
        return False, "Buy button found but disabled: " + " | ".join(b[1] for b in buttons)

    el, label, _ = enabled[0]
    try:
        # Selenium's native click scrolls into view itself; avoid a separate
        # browser round-trip immediately before the click.
        el.click()
        return True, label
    except Exception as e1:
        try:
            driver.execute_script("arguments[0].click();", el)
            return True, f"{label} (JS fallback)"
        except Exception as e2:
            return False, f"Click failed on {label}: {str(e1)[:60]} / {str(e2)[:60]}"


# Show detected purchase buttons on startup
print("[i] Purchase buttons detected right now:")
with driver_lock:
    for _el, _label, _enabled in list_purchase_buttons(driver):
        print(f"    - {_label} | {'enabled' if _enabled else 'DISABLED'}")

# Start background performance log tick & contract sniffer
start_performance_log_listener(driver)

# --- MONITORING LOOP ---
print("\n[ LIVE SPOT & 10-DIGIT PERCENTAGE TRACKER WITH LOSS/PROFIT DETECTION & LOSS HALT ]")
print(f"Condition 1: Digits 0 and 1 must ALL be STRICTLY BELOW {ENTRY_THRESHOLD} % simultaneously")
if USE_SUM_FILTER:
    print(f"Condition 2: Sum of digits {SUM_DIGITS} change over {SUM_LOOKBACK} ticks must be below {SUM_MAX_CHANGE} and at least {SUM_MIN_CHANGE}")
print(f"")
print(f"Condition 3: Difference between 1st least and 2nd least appearing digits must be >= {LEAST_PCT_DIFF_MIN}%")
print(f"Condition 3b: Least appearing digit must be below {LEAST_PCT_MAX}%")
print(f"Condition 4: Most appearing digit must be between {MOST_DIGIT_MIN} and {MOST_DIGIT_MAX}")
print(f"Condition 6: CHOP must be between {CHOP_MIN} and {CHOP_MAX} (chart tab checked every {int(TV_CHECK_INTERVAL)}s)")
if USE_CHOP_TREND:
    print(f"Condition 6b: CHOP must be rising or flat (not falling by more than {CHOP_FLAT_TOLERANCE})")
if USE_HOURLY_CHOP:
    print(f"Condition 6c: 1h CHOP must be between {HOURLY_CHOP_MIN} and {HOURLY_CHOP_MAX} (checked every {int(HOURLY_CHECK_INTERVAL)}s)")
if USE_CCI:
    print(f"Condition 7: CCI must be between {CCI_MIN} and {CCI_MAX} (chart tab checked every {int(TV_CHECK_INTERVAL)}s)")
if USE_ADX:
    print(f"Condition 8: ADX must be between {ADX_MIN} and {ADX_MAX} (chart tab checked every {int(TV_CHECK_INTERVAL)}s)")
    if USE_ADX_TREND:
        print(f"Condition 8b: ADX must be rising or flat (not falling by more than {ADX_FLAT_TOLERANCE})")
if USE_MACD:
    print(f"")
print(f"")
if USE_ATR:
    print(f"Condition 10: ATR must be between {ATR_MIN} and {ATR_MAX} (chart tab checked every {int(TV_CHECK_INTERVAL)}s)")
if CHECK_CONTRACT:
    print(f"Condition 7: Contract must be {REQUIRED_CONTRACT_TYPE} {REQUIRED_BARRIER} (auto-set: {AUTO_SET_CONTRACT})")
if USE_CANDLE_COLOR:
    print(f"TESTS")
print("=" * 120)

last_trade_time = 0
last_processed_count = 0
sum_history = {}         # tick number -> digit sum, for the last SUM_LOOKBACK ticks

try:
    while True:
        # Snapshot one complete tick before any Selenium calls can delay the loop.
        tick_snapshot = tick_state.copy()
        current_count = tick_snapshot["count"]

        # PROCESS ONLY WHEN A NEW TICK ARRIVES
        if current_count > last_processed_count:
            tick_started = time.perf_counter()
            last_processed_count = current_count

            with driver_lock:
                stats, status = extract_all_digit_percentages(driver)
            spot_price = tick_snapshot["quote"]
            last_digit = tick_snapshot["digit"]
            prev_digit = tick_snapshot["prev_digit"]

            current_chop = tv_state["chop"]
            current_chop_change = tv_state["chop_change"]
            current_cci = tv_state["cci"]
            current_adx = tv_state["adx"]
            current_adx_change = tv_state["adx_change"]
            current_macd = tv_state["macd"]
            current_atr = tv_state["atr"]
            current_candle = tv_state["candle"]
            candle_age = time.time() - tv_state["candle_time"] if tv_state["candle_time"] else None

            if stats:
                spot_str = f"Spot: {spot_price} (Last: {last_digit}, Prev tick last digit: {prev_digit})" if spot_price else "Spot: Waiting for ticks..."

                # Sort digits by percentage ascending for least appearing digits
                sorted_digits_asc = sorted(stats.keys(), key=lambda d: stats[d])
                least_digit = sorted_digits_asc[0]
                second_least_digit = sorted_digits_asc[1]

                # Sort digits by percentage descending for most appearing digits
                sorted_digits_desc = sorted(stats.keys(), key=lambda d: stats[d], reverse=True)
                most_digit = sorted_digits_desc[0]

                digit_parts = []
                for d in range(10):
                    tag = ""
                    if d == most_digit:
                        tag = " [L]"
                    elif d == least_digit:
                        tag = " [S]"
                    digit_parts.append(f"[{d}]: {stats[d]:>4.1f}%{tag}")
                digits_output = " | ".join(digit_parts)

                # --- REQUIREMENT: Digits 0 and 1 must all be below ENTRY_THRESHOLD ---
                required_digits = [0, 1]
                all_below_threshold = all(stats[d] < ENTRY_THRESHOLD for d in required_digits)
                entry_str = f"Digits 0, 1 < {ENTRY_THRESHOLD}%: Active" if all_below_threshold else f"Digits 0, 1 < {ENTRY_THRESHOLD}%: Inactive (0: {stats[0]:.1f}%, 1: {stats[1]:.1f}%)"

                # Least Digits Diff Rule (Condition 3) - >= LEAST_PCT_DIFF_MIN
                diff_least_val = stats[second_least_digit] - stats[least_digit]
                rule_least_diff_met = diff_least_val >= LEAST_PCT_DIFF_MIN
                diff_least_str = f"Least Diff (≥{LEAST_PCT_DIFF_MIN}%): {diff_least_val:.1f}%"

                # Least Digit Percentage Rule (Condition 3b) - must be below LEAST_PCT_MAX
                least_pct_ok = stats[least_digit] < LEAST_PCT_MAX
                diff_least_str += f" | Least digit {least_digit}: {stats[least_digit]:.1f}% < {LEAST_PCT_MAX}% ({'Active' if least_pct_ok else 'Inactive'})"

                # Most Digit Range Rule (Condition 4) - only the single most appearing digit
                most_range_ok = MOST_DIGIT_MIN <= most_digit <= MOST_DIGIT_MAX
                rule_most_met = most_range_ok
                diff_most_str = f"Most digit [{MOST_DIGIT_MIN}-{MOST_DIGIT_MAX}]: {most_digit} ({'OK' if most_range_ok else 'Out of range'})"

                # CHOP Rule Check (Condition 6) - must be inside the range
                chop_ok = (current_chop is not None) and (CHOP_MIN <= current_chop <= CHOP_MAX)
                chop_str = f"CHOP: {current_chop} ({'Active' if chop_ok else 'Inactive'})"

                # CHOP Trend Rule Check (Condition 6b) - CHOP must be rising or flat, not falling
                if USE_CHOP_TREND:
                    chop_trend_ok = (current_chop_change is not None) and (current_chop_change >= -CHOP_FLAT_TOLERANCE)
                    if current_chop_change is None:
                        trend_label = "unknown"
                    elif current_chop_change > CHOP_FLAT_TOLERANCE:
                        trend_label = "rising"
                    elif current_chop_change >= -CHOP_FLAT_TOLERANCE:
                        trend_label = "flat"
                    else:
                        trend_label = "falling"
                    chop_str += f" Trend: {trend_label} {'' if current_chop_change is None else f'{current_chop_change:+.2f} '}({'Active' if chop_trend_ok else 'Inactive'})"
                else:
                    chop_trend_ok = True

                # CCI Rule Check (Condition 7)
                if USE_CCI:
                    cci_ok = (current_cci is not None) and (CCI_MIN <= current_cci <= CCI_MAX)
                    cci_str = f"CCI: {current_cci} ({'Active' if cci_ok else 'Inactive'})"
                else:
                    cci_ok = True
                    cci_str = "CCI: off"

                # ADX Rule Check (Condition 8) - must be inside ADX_MIN..ADX_MAX
                if USE_ADX:
                    adx_ok = (current_adx is not None) and (ADX_MIN <= current_adx <= ADX_MAX)
                    adx_str = f"ADX: {current_adx} ({'Active' if adx_ok else 'Inactive'})"
                else:
                    adx_ok = True
                    adx_str = "ADX: off"

                # ADX Trend Rule Check - ADX must be rising or flat, not falling
                if USE_ADX and USE_ADX_TREND:
                    adx_trend_ok = (current_adx_change is not None) and (current_adx_change >= -ADX_FLAT_TOLERANCE)
                    if current_adx_change is None:
                        adx_trend_label = "unknown"
                    elif current_adx_change > ADX_FLAT_TOLERANCE:
                        adx_trend_label = "rising"
                    elif current_adx_change >= -ADX_FLAT_TOLERANCE:
                        adx_trend_label = "flat"
                    else:
                        adx_trend_label = "falling"
                    adx_str += f" Trend: {adx_trend_label} {'' if current_adx_change is None else f'{current_adx_change:+.2f} '}({'Active' if adx_trend_ok else 'Inactive'})"
                else:
                    adx_trend_ok = True

                # MACD Histogram Rule Check (Condition 9) - must be inside MACD_MIN..MACD_MAX
                if USE_MACD:
                    macd_ok = (current_macd is not None) and (MACD_MIN <= current_macd <= MACD_MAX)
                    macd_str = f"MACD: {current_macd} ({'Active' if macd_ok else 'Inactive'})"
                else:
                    macd_ok = True
                    macd_str = "MACD: off"

                # ATR Rule Check - must be inside ATR_MIN..ATR_MAX
                if USE_ATR:
                    atr_ok = (current_atr is not None) and (ATR_MIN <= current_atr <= ATR_MAX)
                    atr_str = f"ATR: {current_atr} ({'Active' if atr_ok else 'Inactive'})"
                else:
                    atr_ok = True
                    atr_str = "ATR: off"

                # Candle Color Rule Check (Condition 12)
                if USE_CANDLE_COLOR:
                    candle_fresh = (candle_age is not None) and (candle_age <= CANDLE_MAX_AGE_SECONDS)
                    candle_ok = candle_fresh and (current_candle == CANDLE_REQUIRED_COLOR)
                    candle_str = f"Candle: {current_candle if candle_fresh else 'unknown'} ({'Active' if candle_ok else 'Inactive'})"
                else:
                    candle_fresh = True
                    candle_ok = True
                    candle_str = "Candle: off"

                # Digit Sum Rule - compare the total now with the total SUM_LOOKBACK ticks earlier
                digit_sum = round(sum(stats[d] for d in SUM_DIGITS), 2)
                sum_history[current_count] = digit_sum
                target = current_count - SUM_LOOKBACK
                # If that exact tick was skipped, allow one up to 2 ticks older
                old_sum = next((sum_history[c] for c in (target, target - 1, target - 2) if c in sum_history), None)
                sum_change = None if old_sum is None else round(digit_sum - old_sum, 2)
                for c in [c for c in sum_history if c < target - 2]:
                    del sum_history[c]
                sum_name = "+".join(str(d) for d in SUM_DIGITS)
                if USE_SUM_FILTER:
                    sum_ok = (sum_change is not None) and (SUM_MIN_CHANGE <= sum_change < SUM_MAX_CHANGE)
                    change_txt = "unknown" if sum_change is None else f"{sum_change:+.1f}"
                    sum_str = f"Sum {sum_name}: {digit_sum:.1f}% change {change_txt} ({'Active' if sum_ok else 'Inactive'})"
                else:
                    sum_ok = True
                    sum_str = f"Sum {sum_name}: {digit_sum:.1f}% (filter off)"

                # Hourly CHOP Rule - needs a recent reading inside the range
                if USE_HOURLY_CHOP:
                    hour_chop = tv_state["chop_1h"]
                    hour_fresh = hour_chop is not None and time.time() - tv_state["chop_1h_time"] <= HOURLY_MAX_AGE_SECONDS
                    hour_chop_ok = hour_fresh and HOURLY_CHOP_MIN <= hour_chop <= HOURLY_CHOP_MAX
                    hour_chop_str = f"1h CHOP: {hour_chop if hour_fresh else 'unknown'} ({'Active' if hour_chop_ok else 'Inactive'})"
                else:
                    hour_fresh, hour_chop_ok, hour_chop_str = True, True, "1h CHOP: off"

                indicators_ok = hour_chop_ok and sum_ok and chop_ok and chop_trend_ok and cci_ok and adx_ok and adx_trend_ok and macd_ok and atr_ok and candle_ok

                # Combined Strategy Trigger
                strategy_triggered = rule_least_diff_met and least_pct_ok and rule_most_met and indicators_ok

                # Spot last digit matches entry digits (0 or 1) and 0, 1 are all below threshold
                spot_matches_entry = (last_digit is not None) and all_below_threshold and (last_digit in TARGET_ENTRY_DIGITS)

                # Previous tick's last digit must be between PREV_DIGIT_MIN and PREV_DIGIT_MAX (5 to 9)
                prev_ok = (prev_digit is not None) and (PREV_DIGIT_MIN <= prev_digit <= PREV_DIGIT_MAX)

                current_time = time.time()
                score_summary = f"[Wins: {contract_state['total_wins']} | Losses: {contract_state['total_losses']} | Net P/L: {contract_state['net_profit']:.2f}]"

                # Check if the loss lockout is active
                in_loss_lockout = current_time < contract_state["loss_cooldown_until"]

                # Pre-arm: once the strategy conditions are met, make sure the contract is Over 3
                # BEFORE the entry digit shows up, so the Buy click isn't late.
                if CHECK_CONTRACT and AUTO_SET_CONTRACT and strategy_triggered and not in_loss_lockout:
                    already_set, _ = contract_is_over_3()
                    if not already_set:
                        schedule_over_3_setup(driver)

                if in_loss_lockout:
                    halt_remaining = int(contract_state["loss_cooldown_until"] - current_time) + 1
                    signal_msg = f"⏳ LOSS HALT ACTIVE! Paused for {halt_remaining}s more | {score_summary}"
                elif strategy_triggered and spot_matches_entry and prev_ok:
                    if (current_time - last_trade_time) > COOLDOWN_SECONDS:
                        contract_ok, contract_msg = contract_is_over_3()
                        if not contract_ok:
                            signal_msg = f"⚠️ All conditions met but contract is not Over {REQUIRED_BARRIER}: {contract_msg} - skipped | {score_summary}"
                        else:
                            signal_msg = f"🔥 FULL EXECUTION TRIGGER! Spot last digit ({last_digit}) matched Entry | {contract_msg} | {score_summary}"
                            if AUTO_TRADE:
                                click_started = time.perf_counter()
                                with driver_lock:
                                    lock_acquired = time.perf_counter()
                                    ok, detail = execute_trade_click(driver)
                                click_finished = time.perf_counter()
                                lock_wait = lock_acquired - click_started
                                click_elapsed = click_finished - lock_acquired
                                processing_elapsed = click_finished - tick_started
                                tick_age = max(0.0, time.time() - tick_snapshot["time"])
                                if ok:
                                    print(f"\n[✓] {spot_str} | {signal_msg} -> BUY CLICK SENT; tick age {tick_age:.3f}s, processing {processing_elapsed:.3f}s (lock wait {lock_wait:.3f}s, lookup/click {click_elapsed:.3f}s): {detail}")
                                    last_trade_time = time.time()
                                else:
                                    print(f"\n[!] {spot_str} | {signal_msg} -> Buy click failed; tick age {tick_age:.3f}s, processing {processing_elapsed:.3f}s (lock wait {lock_wait:.3f}s, lookup/click {click_elapsed:.3f}s): {detail}")
                            else:
                                print(f"\n[DEMO MODE] {spot_str} | {signal_msg} -> Set AUTO_TRADE = True to click.")
                                last_trade_time = current_time
                    else:
                        remaining = int(COOLDOWN_SECONDS - (current_time - last_trade_time)) + 1
                        signal_msg = f"🔥 FULL EXECUTION TRIGGER! (Cooldown active: {remaining}s remaining) | {score_summary}"
                elif strategy_triggered and (last_digit in TARGET_ENTRY_DIGITS) and not all_below_threshold:
                    signal_msg = f"Entry digit {last_digit} hit but skipped (Digits 0, 1 must all be < {ENTRY_THRESHOLD}%) | {score_summary}"
                elif strategy_triggered and spot_matches_entry:
                    signal_msg = f"Entry digit {last_digit} hit but previous tick's last digit is {prev_digit} (needs {PREV_DIGIT_MIN}-{PREV_DIGIT_MAX}) - skipped | {score_summary}"
                elif (rule_least_diff_met and least_pct_ok and rule_most_met) and not indicators_ok:
                    reasons = []
                    if not sum_ok:
                        if sum_change is None:
                            reasons.append(f"Digit sum change unknown (needs {SUM_LOOKBACK} ticks of history)")
                        else:
                            reasons.append(f"Digit sum moved {sum_change:+.1f} (needs {SUM_MIN_CHANGE} to below {SUM_MAX_CHANGE})")
                    if not hour_chop_ok:
                        if not hour_fresh:
                            reasons.append("No fresh 1h CHOP value")
                        else:
                            reasons.append(f"1h CHOP out of range ({hour_chop} not in {HOURLY_CHOP_MIN} to {HOURLY_CHOP_MAX})")
                    if not chop_ok:
                        if current_chop is None:
                            reasons.append("No CHOP value read yet")
                        else:
                            reasons.append(f"CHOP out of range ({current_chop} not in {CHOP_MIN} to {CHOP_MAX})")
                    if not chop_trend_ok:
                        if current_chop_change is None:
                            reasons.append("CHOP trend unknown (needs two readings)")
                        else:
                            reasons.append(f"CHOP falling ({current_chop_change:+.2f}, needs rising or flat)")
                    if not cci_ok:
                        if current_cci is None:
                            reasons.append("No CCI value read yet")
                        else:
                            reasons.append(f"CCI out of range ({current_cci} not in {CCI_MIN} to {CCI_MAX})")
                    if not adx_ok:
                        if current_adx is None:
                            reasons.append("No ADX value read yet")
                        else:
                            reasons.append(f"ADX out of range ({current_adx} not in {ADX_MIN} to {ADX_MAX})")
                    if not adx_trend_ok:
                        if current_adx_change is None:
                            reasons.append("ADX trend unknown (needs two readings)")
                        else:
                            reasons.append(f"ADX falling ({current_adx_change:+.2f}, needs rising or flat)")
                    if not macd_ok:
                        if current_macd is None:
                            reasons.append("No MACD value read yet")
                        else:
                            reasons.append(f"MACD out of range ({current_macd} not in {MACD_MIN} to {MACD_MAX})")
                    if not atr_ok:
                        if current_atr is None:
                            reasons.append("No ATR value read yet")
                        else:
                            reasons.append(f"ATR out of range ({current_atr} not in {ATR_MIN} to {ATR_MAX})")
                    if not candle_ok:
                        if not candle_fresh:
                            reasons.append("No fresh candle color read yet")
                        else:
                            reasons.append(f"Candle is {current_candle}, needs {CANDLE_REQUIRED_COLOR}")
                    signal_msg = f"Waiting... {'; '.join(reasons)} | {score_summary}"
                elif strategy_triggered:
                    signal_msg = f"Strategy Ready (Least Diff: {diff_least_val:.1f}%, Most digit: {most_digit})... Waiting for Digits 0, 1 < {ENTRY_THRESHOLD}% & Spot Match | {score_summary}"
                else:
                    signal_msg = f"Waiting... (Least Met: {rule_least_diff_met} | Least Below {LEAST_PCT_MAX}%: {least_pct_ok} | Most Met: {rule_most_met} | Sum OK: {sum_ok} | 1h CHOP OK: {hour_chop_ok} | CHOP OK: {chop_ok} | CHOP Trend OK: {chop_trend_ok} | CCI OK: {cci_ok} | ADX OK: {adx_ok} | ADX Trend OK: {adx_trend_ok} | MACD OK: {macd_ok} | ATR OK: {atr_ok} | Candle OK: {candle_ok}) | {score_summary}"

                # Print each new tick cleanly on its own line
                print(f"{spot_str}  ||  {digits_output}  ||  {entry_str}  ||  {sum_str}  ||  {diff_least_str}  ||  {diff_most_str}  ||  {chop_str}  ||  {hour_chop_str}  ||  {cci_str}  ||  {adx_str}  ||  {macd_str}  ||  {atr_str}  ||  {candle_str}  ||  {signal_msg}")
            else:
                print(f"[!] {status}")

            # Do chart-tab work only after this tick's entry decision and any
            # Buy click. A due refresh must not delay the current signal.
            refresh_indicators()
            refresh_hourly_chop()

        time.sleep(LOOP_DELAY)

except KeyboardInterrupt:
    print(f"\n\n[!] Monitoring stopped by user. Final Stats -> Wins: {contract_state['total_wins']}, Losses: {contract_state['total_losses']}, Net P/L: {contract_state['net_profit']:.2f}")
