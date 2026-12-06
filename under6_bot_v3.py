import json
import threading
import time
import urllib.request
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains

# --- STRATEGY CONFIGURATION ---
ENTRY_THRESHOLD = 12.7          # Digits 8 and 9 must both be BELOW this percentage
TARGET_ENTRY_DIGITS = [8, 9]       # Valid entry digits to trade when conditions are met

PREV_DIGIT_MIN = 0              # The previous tick's last digit must be between
PREV_DIGIT_MAX = 4              # PREV_DIGIT_MIN and PREV_DIGIT_MAX

# --- LEAST DIGIT SPREAD/DIFFERENCE FILTER ---
LEAST_PCT_DIFF_MIN = 0.0        # Min % difference between 1st least and 2nd least appearing digits

# --- CHOP / STABILITY CONFIGURATION (read from the TradingView/chart tab) ---
CHOP_MIN = 45.0
CHOP_MAX = 70.0

# --- CCI CONFIGURATION ---
USE_CCI = True
CCI_MIN = -180.0
CCI_MAX = -100.0

# --- ADX CONFIGURATION ---
USE_ADX = True
ADX_MIN = 20.0
ADX_MAX = 50.0

# --- MACD HISTOGRAM CONFIGURATION ---
USE_MACD = True
MACD_MIN = -70.0
MACD_MAX = -15.0

# The chart is now read by a background thread on its own driver, so this can be short
# without ever blocking the trade loop.
TV_CHECK_INTERVAL = 15.0
TV_TAB_KEYWORDS = ["tradingview", "charts.deriv"]

AUTO_TRADE = True
COOLDOWN_SECONDS = 10
LOSS_HALT_SECONDS = 120

# Leave empty ("") to automatically click the main green Buy button,
# or set a word from the button text, e.g., "buy".
BUTTON_KEYWORD = ""
LOOP_DELAY = 0.02               # Faster loop poll (was 0.1)

# --- CONTRACT CHECK / AUTO-SET (Under 6) ---
CHECK_CONTRACT = True
AUTO_SET_CONTRACT = True
REQUIRED_CONTRACT_TYPE = "DIGITUNDER"
CONTRACT_BUTTON_LABEL = "Under"
REQUIRED_BARRIER = "6"
SETUP_RETRY_SECONDS = 12.0
DEBUG_CLICKS = True

# --- CONNECT TO CHROME (main driver: DTrader tab, ticks, clicks) ---
chrome_options = Options()
chrome_options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")
chrome_options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

try:
    driver = webdriver.Chrome(options=chrome_options)
    print("[✓] Connected to live Chrome session.")
except Exception as e:
    print(f"[✗] Connection error: {e}")
    exit()

# Second, independent connection used ONLY for reading the chart tab in the background.
driver_tv = None
try:
    tv_options = Options()
    tv_options.add_experimental_option("debuggerAddress", "127.0.0.1:9222")
    driver_tv = webdriver.Chrome(options=tv_options)
    print("[✓] Second driver connected for chart reading.")
except Exception as e:
    print(f"[!] Couldn't open the second driver for the chart: {e}")


# --- TAB MANAGEMENT ---
driver_lock = threading.RLock()
tab_handles = {"dtrader": None, "tv": None}


def find_tabs(driver):
    """Finds the DTrader tab and chart tab via Chrome's debug endpoint (no tab switching)."""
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

if tab_handles["tv"] and driver_tv is not None:
    print("[✓] TradingView/chart tab found.")
else:
    print("[!] Chart tab or second driver NOT available. CHOP/CCI/ADX/MACD can't be read, so no trades will fire.")


# --- CHART TAB INDICATOR READING (CHOP + CCI + ADX + MACD) ---
tv_state = {
    "chop": None,
    "cci": None,
    "adx": None,
    "macd": None,
}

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


def scan_frames_for_indicators(drv, found, depth=0):
    """Reads indicators from the current document, then searches iframes until everything needed is found."""
    try:
        res = drv.execute_script(TV_INDICATORS_JS)
    except Exception:
        res = None
    if res:
        for k in ("chop", "cci", "adx", "macd"):
            if found.get(k) is None and res.get(k) is not None:
                found[k] = res[k]

    if all(found.get(k) is not None for k in needed_keys()) or depth >= 3:
        return

    try:
        frames = drv.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        return

    for frame in frames:
        try:
            drv.switch_to.frame(frame)
        except Exception:
            continue
        try:
            scan_frames_for_indicators(drv, found, depth + 1)
        finally:
            try:
                drv.switch_to.parent_frame()
            except Exception:
                pass
        if all(found.get(k) is not None for k in needed_keys()):
            return


def tv_worker():
    """Background thread: keeps tv_state fresh using its own driver, parked on the chart tab.
    The main trade loop never waits on this; it just reads the cached values."""
    try:
        driver_tv.switch_to.window(tab_handles["tv"])
    except Exception as e:
        print(f"[!] Chart driver couldn't attach to the chart tab: {e}")
        return

    last_print = {}
    while True:
        found = {"chop": None, "cci": None, "adx": None, "macd": None}
        try:
            driver_tv.switch_to.default_content()
            scan_frames_for_indicators(driver_tv, found)
        except Exception as e:
            print(f"\n[!] Chart read failed: {str(e)[:100]}")

        for k in ("chop", "cci", "adx", "macd"):
            if found.get(k) is not None:
                tv_state[k] = float(found[k]["v"])
                last_print[k] = found[k]["t"]

        for k in needed_keys():
            if found.get(k) is None:
                print(f"\n[!] {k.upper()} not found on chart tab (is the indicator on the chart?)")

        time.sleep(TV_CHECK_INTERVAL)


if tab_handles["tv"] and driver_tv is not None:
    threading.Thread(target=tv_worker, daemon=True).start()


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

contract_state = {
    "contract_id": None,
    "status": "idle",
    "profit": 0.0,
    "total_wins": 0,
    "total_losses": 0,
    "net_profit": 0.0,
    "loss_cooldown_until": 0.0
}

# --- UNDER 6 CONTRACT CHECK / AUTO-SET ---
proposal_state = {}
setup_state = {"last_attempt": 0.0, "running": False}
setup_state_lock = threading.Lock()


def contract_is_set():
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


def wait_for_contract(since, timeout=4.0):
    """Waits for DTrader to send a NEW proposal that matches the required contract."""
    end = time.time() + timeout
    while time.time() < end:
        p = proposal_state.get(REQUIRED_CONTRACT_TYPE)
        if p and p["time"] > since and p["barrier"] == str(REQUIRED_BARRIER):
            return True
        time.sleep(0.1)
    return False


def ensure_contract(driver):
    """Clicks Under, waits for the digit grid, then clicks the barrier digit (retrying) until DTrader confirms."""
    t0 = time.time()
    with driver_lock:
        type_clicked = click_by_text(driver, CONTRACT_BUTTON_LABEL)
    if not type_clicked:
        return False, f"couldn't find the {CONTRACT_BUTTON_LABEL} button on the page"

    # Wait outside driver_lock so tick processing and the network listener can continue.
    if wait_for_contract(t0, timeout=0.8):
        return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"

    other = "4" if str(REQUIRED_BARRIER) != "4" else "5"
    for attempt in range(1, 4):
        t1 = time.time()
        if attempt == 2:
            with driver_lock:
                click_by_text(driver, other, "Last digit prediction")
            time.sleep(0.2)
            t1 = time.time()
        with driver_lock:
            digit_clicked = click_by_text(driver, str(REQUIRED_BARRIER), "Last digit prediction")
        if not digit_clicked:
            time.sleep(0.2)
            continue
        if wait_for_contract(t1, timeout=1.0):
            return True, f"set to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}"
    return False, f"clicked {CONTRACT_BUTTON_LABEL} but couldn't get digit {REQUIRED_BARRIER} confirmed by DTrader"


def schedule_contract_setup(driver):
    """Set the contract on a worker thread so retries never block the tick loop."""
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
            ok, message = ensure_contract(driver)
            print(f"\n[⚙] Setting contract to {CONTRACT_BUTTON_LABEL} {REQUIRED_BARRIER}: {'✓' if ok else '✗'} {message}")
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
                                        # Format with the symbol's real decimal places so 528.8 becomes "528.80"
                                        pip = tick_data.get("pip_size")
                                        if pip is not None:
                                            quote_str = f"{float(quote_val):.{int(pip)}f}"
                                        else:
                                            quote_str = str(quote_val)
                                        if len(quote_str) >= 1:
                                            digit = int(quote_str[-1])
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

                            # 2. Parse Contract Results (Win / Loss Detection + Halt Trigger)
                            if "proposal_open_contract" in payload or "buy" in payload:
                                data = json.loads(payload)
                                msg_type = data.get("msg_type")

                                if msg_type == "buy":
                                    buy_info = data.get("buy", {})
                                    c_id = buy_info.get("contract_id")
                                    if c_id:
                                        contract_state["contract_id"] = c_id
                                        contract_state["status"] = "open"
                                        print(f"\n[+] Contract Purchased | ID: {c_id}")

                                elif msg_type == "proposal_open_contract":
                                    poc = data.get("proposal_open_contract", {})
                                    if poc.get("is_sold") == 1:
                                        profit = float(poc.get("profit", 0.0))
                                        contract_state["profit"] = profit
                                        contract_state["net_profit"] += profit

                                        if profit < 0:
                                            contract_state["status"] = "lost"
                                            contract_state["total_losses"] += 1
                                            contract_state["loss_cooldown_until"] = time.time() + LOSS_HALT_SECONDS
                                            print(f"\n[✗] TRADE RESULT: LOSS ❌ | Pr
