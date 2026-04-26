#!/usr/bin/env python3
"""
BlastWave v3.3
─────────────────────────────────────────────────────────────────────────────
• Per-send error/fail codes shown live on dashboard
• Automatic SMTP + proxy health check before send AND every 100 sends
• Full proxy rotation through every send (when enabled)
• Strict SMTP error code capture: AUTH, QUOTA, RATE-LIMIT, BLOCK, etc.
• One worker thread per working SMTP account (true parallel sending)
• Delay is per-worker so other accounts keep sending during delays
• Thread-safe done.txt, fail logs, and display
"""
import os, sys, json, time, random, string, smtplib, socket, ssl
import threading, logging, re, shutil, zipfile, subprocess, base64, hashlib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from queue import Queue, Empty
from collections import deque

try:
    import socks
    HAS_SOCKS = True
except ImportError:
    HAS_SOCKS = False

# ─── Version & Paths ──────────────────────────────────────────────────────────
VERSION       = "3.3"
BASE_DIR      = os.path.dirname(os.path.abspath(__file__))
CAMPAIGNS_DIR = os.path.join(BASE_DIR, "campaigns")
ELP_DIR       = os.path.join(BASE_DIR, "elp")

# ─── ANSI colours ─────────────────────────────────────────────────────────────
R = "\033[31m"; G = "\033[32m"; Y = "\033[33m"; B = "\033[34m"
C = "\033[36m"; W = "\033[37m"; D = "\033[90m"; X = "\033[0m"
BOLD = "\033[1m"

# ─── Logging ──────────────────────────────────────────────────────────────────
os.makedirs(os.path.join(BASE_DIR, "logs"), exist_ok=True)
_log_path = os.path.join(BASE_DIR, "logs",
                         f"blastwave_{datetime.now().strftime('%Y%m%d')}.log")
_handler = logging.FileHandler(_log_path, encoding='utf-8')
_handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s | %(message)s'))
logger = logging.getLogger("BW")
logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

# ─── Utility helpers ──────────────────────────────────────────────────────────
def clear():
    os.system('cls' if os.name == 'nt' else 'clear')

def cprint(t, col=W):
    print(f"{col}{t}{X}")

def pause():
    safe_input(f"\n    {D}Press Enter to continue…{X}")

def safe_input(prompt=""):
    try:    return input(prompt)
    except: return ""

def safe_int(v, default=0):
    try:    return int(str(v).strip())
    except: return default

def safe_float(v, default=0.0):
    try:    return float(str(v).strip())
    except: return default

def load_json(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None

def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        return True
    except Exception:
        return False

def load_lines(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            return [l.rstrip('\r\n') for l in f
                    if l.strip() and not l.strip().startswith('#')]
    except Exception:
        return []

def save_lines(path, lines):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.writelines(str(l) + "\n" for l in lines)
        return True
    except Exception:
        return False

def open_in_browser(path):
    try:
        if os.name == 'nt': os.startfile(path)
        elif sys.platform == 'darwin': subprocess.run(['open', path])
        else: subprocess.run(['xdg-open', path])
    except Exception: pass

def open_in_editor(path):
    try:
        if os.name == 'nt': os.startfile(path)
        elif sys.platform == 'darwin': subprocess.run(['open', '-e', path])
        else:
            for ed in ['nano', 'vi', 'vim', 'gedit', 'kate']:
                try: subprocess.run([ed, path]); return
                except FileNotFoundError: continue
    except Exception: pass

# ─── SMTP error classifier ────────────────────────────────────────────────────
def classify_smtp_error(exc):
    """
    Return a short, human-readable error code from any SMTP exception.
    This is what appears on the dashboard and in fail logs.
    """
    msg = ""
    code = 0

    if isinstance(exc, smtplib.SMTPAuthenticationError):
        code = exc.smtp_code
        raw  = exc.smtp_error
        msg  = raw.decode(errors='replace') if isinstance(raw, bytes) else str(raw)
        # Classify common auth error patterns
        if '535' in str(code) or 'authentication' in msg.lower():
            if 'quota' in msg.lower() or 'limit' in msg.lower():
                return f"535 QUOTA/RATE-LIMIT: {msg[:80]}"
            if 'block' in msg.lower() or 'suspend' in msg.lower():
                return f"535 ACCOUNT-BLOCKED: {msg[:80]}"
            return f"{code} AUTH-FAIL: {msg[:80]}"
        return f"{code} AUTH-ERR: {msg[:80]}"

    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "550 RECIPIENT-REFUSED (bad address)"

    if isinstance(exc, smtplib.SMTPSenderRefused):
        code = exc.smtp_code
        msg  = str(exc.smtp_error)
        return f"{code} SENDER-REFUSED: {msg[:60]}"

    if isinstance(exc, smtplib.SMTPDataError):
        code = exc.smtp_code
        msg  = str(exc.smtp_error)
        if '550' in str(code): return f"550 CONTENT-REJECTED: {msg[:60]}"
        if '421' in str(code): return f"421 RATE-LIMITED: {msg[:60]}"
        if '452' in str(code): return f"452 QUOTA-EXCEEDED: {msg[:60]}"
        return f"{code} DATA-ERR: {msg[:60]}"

    if isinstance(exc, smtplib.SMTPConnectError):
        return f"CONNECT-FAIL: {str(exc)[:80]}"

    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return "SERVER-DISCONNECTED"

    if isinstance(exc, smtplib.SMTPException):
        return f"SMTP-ERR: {str(exc)[:80]}"

    if isinstance(exc, socket.timeout):
        return "TIMEOUT"

    if isinstance(exc, (ConnectionRefusedError, ConnectionResetError)):
        return f"CONN-REFUSED: {str(exc)[:60]}"

    if isinstance(exc, OSError):
        return f"SOCKET-ERR: {str(exc)[:60]}"

    return f"ERR: {str(exc)[:80]}"

# ─── Proxy parser ─────────────────────────────────────────────────────────────
def parse_proxy(p_str):
    p_type = "socks5"
    if re.match(r'^https?://', p_str, re.I):
        p_type = "http"
    p_str = re.sub(r'^(socks5|socks4|https?)://', '', p_str, flags=re.I)
    user = pwd = ""
    if '@' in p_str:
        creds, p_str = p_str.rsplit('@', 1)
        if ':' in creds: user, pwd = creds.split(':', 1)
        else: user = creds
    host, _, port_s = p_str.partition(':')
    return p_type, host, safe_int(port_s, 1080), user, pwd

# ─── SMTP connection ──────────────────────────────────────────────────────────
def connect_smtp(account, proxy_str=None, timeout=15):
    """
    Open and authenticate an SMTP connection.
    Strategy order: SMTP_SSL → STARTTLS:587 → STARTTLS:port → plain SMTP
    Auth errors are re-raised immediately (no retry benefit).
    Returns authenticated smtplib server object.
    """
    host = (account.get('host') or '').strip()
    port = safe_int(account.get('port'), 587)
    user = (account.get('user') or '').strip()
    pwd  = (account.get('pass') or account.get('password') or '').strip()

    if not host: raise ValueError(f"Missing SMTP host for {user!r}")
    if not user: raise ValueError(f"Missing SMTP user for {host!r}")

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    errors = []

    def _raw_sock(p):
        if proxy_str and HAS_SOCKS:
            pt, ph, pp, pu, ppw = parse_proxy(proxy_str)
            s = socks.socksocket()
            s.set_proxy(getattr(socks, pt.upper()), ph, pp, True,
                        pu or None, ppw or None)
            s.settimeout(timeout)
            s.connect((host, p))
        else:
            s = socket.create_connection((host, p), timeout=timeout)
        return s

    # 1. SMTP_SSL (best for port 465)
    try:
        if proxy_str and HAS_SOCKS:
            raw     = _raw_sock(port)
            wrapped = ctx.wrap_socket(raw, server_hostname=host)
            server  = smtplib.SMTP_SSL.__new__(smtplib.SMTP_SSL)
            smtplib.SMTP.__init__(server, timeout=timeout)
            server.sock  = wrapped
            server.file  = wrapped.makefile('rb')
            server._host = host
            server.ehlo()
        else:
            server = smtplib.SMTP_SSL(host, port, context=ctx, timeout=timeout)
        server.login(user, pwd)
        return server
    except smtplib.SMTPAuthenticationError:
        raise
    except Exception as e:
        errors.append(f"SSL:{port}: {e}")

    # 2. STARTTLS on 587
    try:
        if proxy_str and HAS_SOCKS:
            raw = _raw_sock(587)
            srv = smtplib.SMTP.__new__(smtplib.SMTP)
            smtplib.SMTP.__init__(srv, timeout=timeout)
            srv.sock = raw; srv.file = raw.makefile('rb'); srv._host = host
            srv.ehlo()
        else:
            srv = smtplib.SMTP(host, 587, timeout=timeout)
            srv.ehlo()
        srv.starttls(context=ctx); srv.ehlo()
        srv.login(user, pwd)
        return srv
    except smtplib.SMTPAuthenticationError:
        raise
    except Exception as e:
        errors.append(f"STARTTLS:587: {e}")

    # 3. STARTTLS on configured port (if not 587)
    if port != 587:
        try:
            srv = smtplib.SMTP(host, port, timeout=timeout)
            srv.ehlo(); srv.starttls(context=ctx); srv.ehlo()
            srv.login(user, pwd)
            return srv
        except smtplib.SMTPAuthenticationError:
            raise
        except Exception as e:
            errors.append(f"STARTTLS:{port}: {e}")

    # 4. Plain SMTP
    try:
        srv = smtplib.SMTP(host, port, timeout=timeout)
        srv.ehlo(); srv.login(user, pwd)
        return srv
    except smtplib.SMTPAuthenticationError:
        raise
    except Exception as e:
        errors.append(f"PLAIN:{port}: {e}")

    raise ConnectionError(f"Cannot connect to {host}:{port} – " + " | ".join(errors))

# ─── Proxy health check ───────────────────────────────────────────────────────
def test_proxy(proxy_str, timeout=8):
    """
    Quick connectivity test for a proxy.
    Returns (ok: bool, detail: str).
    """
    if not HAS_SOCKS:
        return False, "PySocks not installed"
    try:
        pt, ph, pp, pu, ppw = parse_proxy(proxy_str)
        s = socks.socksocket()
        s.set_proxy(getattr(socks, pt.upper()), ph, pp, True,
                    pu or None, ppw or None)
        s.settimeout(timeout)
        s.connect(("smtp.gmail.com", 443))
        s.close()
        return True, f"{pt}://{ph}:{pp}"
    except Exception as e:
        return False, str(e)[:80]

# ─── Failed Log Manager ───────────────────────────────────────────────────────
class FailedLogManager:
    def __init__(self, campaign_dir):
        self.log_dir = os.path.join(campaign_dir, "logs")
        os.makedirs(self.log_dir, exist_ok=True)

    def _today_path(self):
        return os.path.join(self.log_dir,
                            f"failed_{datetime.now().strftime('%Y%m%d')}.jsonl")

    def log_failure(self, email, tried_accounts, proxy, error_code):
        entry = {
            "ts":    datetime.now().isoformat(),
            "email": email,
            "tried": tried_accounts if isinstance(tried_accounts, list)
                     else [str(tried_accounts)],
            "proxy": proxy or "direct",
            "error": str(error_code)[:400],
        }
        try:
            with open(self._today_path(), 'a', encoding='utf-8') as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass

    def get_logs(self):
        try:
            return sorted(
                [f for f in os.listdir(self.log_dir)
                 if f.startswith("failed_") and f.endswith(".jsonl")],
                reverse=True)
        except Exception:
            return []

    def _load_entries(self, fname):
        path = os.path.join(self.log_dir, fname)
        entries = []
        try:
            with open(path, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try: entries.append(json.loads(line))
                        except Exception: pass
        except Exception:
            pass
        return entries

    def show_interactive(self, bw):
        while True:
            clear()
            logs = self.get_logs()
            cprint(f"\n    {'='*62}", C)
            cprint(f"    FAILED LOGS  ({len(logs)} file(s))", C)
            cprint(f"    {'='*62}\n", C)
            if not logs:
                cprint("    No failed logs found.", D); pause(); return
            for i, fname in enumerate(logs, 1):
                n = len(self._load_entries(fname))
                cprint(f"    [{i}] {fname}  ({n} entries)", W)
            print(f"\n    {W}[V]{X} View  {W}[R]{X} Resend  {W}[0]{X} Back")
            ch = safe_input("\n    Choice: ").strip().upper()
            if ch == '0': return
            elif ch in ('V', 'R'):
                idx = safe_int(safe_input("    File #: "), 0) - 1
                if 0 <= idx < len(logs):
                    if ch == 'V': self._view_manage(logs[idx], bw)
                    else:
                        entries = self._load_entries(logs[idx])
                        emails  = [e['email'] for e in entries if e.get('email')]
                        if emails: bw.send_campaign_from_list(emails, f"Resend_{logs[idx]}")
            else:
                idx = safe_int(ch, 0) - 1
                if 0 <= idx < len(logs): self._view_manage(logs[idx], bw)

    def _view_manage(self, fname, bw):
        while True:
            clear()
            entries = self._load_entries(fname)
            cprint(f"\n    {fname}  ({len(entries)} entries)\n", C)
            display = entries[-20:]
            for i, e in enumerate(display, 1):
                err = str(e.get('error', ''))[:55]
                cprint(f"    [{i:2d}] {e.get('email','?'):<38} {err}", W)
            print(f"\n    {W}[A]{X} Resend all  {W}[S]{X} Resend selected  "
                  f"{W}[C]{X} Clear  {W}[0]{X} Back")
            ch = safe_input("\n    Choice: ").strip().upper()
            if ch == '0': return
            elif ch == 'A':
                emails = [e['email'] for e in entries if e.get('email')]
                if emails: bw.send_campaign_from_list(emails, f"Resend_{fname}")
                return
            elif ch == 'S':
                sel = safe_input("    Numbers (1,3,5) or range (1-10): ").strip()
                try:
                    if '-' in sel:
                        a, b = map(int, sel.split('-'))
                        idxs = list(range(a - 1, b))
                    else:
                        idxs = [int(x) - 1 for x in sel.split(',')]
                    emails = [display[i]['email'] for i in idxs
                              if 0 <= i < len(display) and display[i].get('email')]
                    if emails: bw.send_campaign_from_list(emails, f"Resend_sel")
                except Exception:
                    cprint("    [!] Invalid selection.", R); pause()
            elif ch == 'C':
                if safe_input(f"    Delete {fname}? (yes/n): ").lower() == 'yes':
                    try: os.remove(os.path.join(self.log_dir, fname))
                    except Exception: pass
                    return

# ─── Live Send Display ────────────────────────────────────────────────────────
class LiveSendDisplay:
    """
    Thread-safe live terminal dashboard.
    Shows progress bar, rate, ETA, and a rolling table of the last N sends
    with full error codes for every failure.
    """
    MAX_ROWS = 12

    def __init__(self, total):
        self.total      = total
        self.sent       = 0
        self.failed     = 0
        self.start      = time.time()
        self.rows       = deque(maxlen=self.MAX_ROWS)
        self.lock       = threading.Lock()
        self._lines     = 0
        self.health_log = deque(maxlen=6)   # health-check events
        self._paused    = False

    def update(self, email, smtp_user, proxy, ok, error_code=""):
        with self.lock:
            if ok: self.sent += 1
            else:  self.failed += 1
            status_str = f"{G}OK{X}" if ok else f"{R}FAIL{X}"
            self.rows.append((email, smtp_user or "?",
                               proxy or "direct", status_str, error_code))
            self._draw()

    def add_health_event(self, msg):
        with self.lock:
            ts = datetime.now().strftime('%H:%M:%S')
            self.health_log.append(f"{D}[{ts}]{X} {msg}")
            self._draw()

    def pause_display(self, msg):
        """Freeze display and show a health-check in progress message."""
        with self.lock:
            self._paused = True
            print(f"\n\n    {Y}[AUTO-CHECK]{X} {msg}\n")

    def resume_display(self):
        with self.lock:
            self._paused = False
            self._lines  = 0
            self._draw()

    def _draw(self):
        if self._paused:
            return
        cur    = self.sent + self.failed
        ela    = max(time.time() - self.start, 0.001)
        rate   = cur / ela
        eta    = int((self.total - cur) / max(rate, 0.001))
        pct    = cur / max(self.total, 1) * 100
        filled = int(40 * pct / 100)
        bar    = f"{G}{'█' * filled}{D}{'░' * (40 - filled)}{X}"

        if self._lines:
            print(f"\033[{self._lines}A\033[J", end="")

        lines = [
            f"\n    {B}{'─'*70}{X}",
            f"    {C}{BOLD}BLASTWAVE v{VERSION}  –  LIVE SENDING{X}  "
            f"{D}[Ctrl+C to stop]{X}",
            f"    {B}{'─'*70}{X}",
            f"    [{bar}] {pct:.1f}%  {D}({cur}/{self.total}){X}",
            f"    {G}Sent:{self.sent:<7}{X}{R}Failed:{self.failed:<7}{X}"
            f"Rate:{Y}{rate*3600:.0f}/hr{X}  "
            f"ETA:{Y}{eta//60}m{eta%60}s{X}",
        ]

        # Health events
        if self.health_log:
            lines.append(f"    {B}{'─'*70}{X}")
            for hline in self.health_log:
                lines.append(f"    {hline}")

        # Send table
        lines.append(f"    {B}{'─'*70}{X}")
        lines.append(
            f"    {D}{'Email':<36}{'SMTP':<26}{'Proxy':<16}{'St':<6}Error{X}")
        lines.append(f"    {D}{'─'*36}{'─'*26}{'─'*16}{'─'*6}{'─'*20}{X}")

        for (em, sm, pr, st, er) in self.rows:
            em = (em[:33] + "..") if len(em) > 35 else em
            sm = (sm[:23] + "..") if len(sm) > 25 else sm
            pr = (pr[:13] + "..") if len(pr) > 15 else pr
            er_s = f" {D}{er[:28]}{X}" if er else ""
            lines.append(f"    {em:<36}{sm:<26}{pr:<16}{st:<6}{er_s}")

        out = "\n".join(lines) + "\n"
        print(out, end="", flush=True)
        self._lines = len(lines) + 1

    def finalize(self):
        ela = max(time.time() - self.start, 0.001)
        print(f"\n\n    {'='*70}")
        cprint(f"    {BOLD}CAMPAIGN COMPLETE{X}", C)
        cprint(f"    Sent:     {self.sent}", G)
        cprint(f"    Failed:   {self.failed}", R)
        cprint(f"    Duration: {int(ela//60)}m {int(ela%60)}s", W)
        if self.sent:
            cprint(f"    Rate:     {self.sent/ela*3600:.0f} emails/hr", W)
        print(f"    {'='*70}")

# ─── Campaign Manager ─────────────────────────────────────────────────────────
class CampaignManager:
    def __init__(self):
        os.makedirs(CAMPAIGNS_DIR, exist_ok=True)

    def list_campaigns(self):
        try:
            return sorted(d for d in os.listdir(CAMPAIGNS_DIR)
                          if os.path.isdir(os.path.join(CAMPAIGNS_DIR, d))
                          and not d.startswith('_'))
        except Exception:
            return []

    def get_dir(self, name):  return os.path.join(CAMPAIGNS_DIR, name)
    def exists(self, name):   return os.path.isdir(self.get_dir(name))

    def create(self, name):
        d = self.get_dir(name)
        if os.path.exists(d):
            return False, "Campaign already exists."
        try:
            for sub in ["config", "letters_html", "letters_txt", "logs", "attachment"]:
                os.makedirs(os.path.join(d, sub))
            save_json(os.path.join(d, "config", "email_config.json"), {
                "fromName": "Campaign Sender", "subject": "Important Update",
                "replyToEmail": "", "smtpRotate": 1, "proxyEnabled": 0,
                "proxyRotation": 1, "attachment": 0, "delaySec": 2,
                "threads": 5, "headerPriority": 2, "letterType": 1,
                "rotateLetters": 1, "rotateSubjects": 1,
                "rotateFromNames": 0, "rotateReplyTo": 0, "timezone": "UTC",
                "autoCheckEvery": 100,
            })
            save_json(os.path.join(d, "config", "smtp_config.json"), [])
            save_lines(os.path.join(d, "proxies.txt"),
                       ["# One proxy per line: host:port | user:pass@host:port",
                        "# Prefix socks5:// for SOCKS5, http:// for HTTP proxy"])
            save_lines(os.path.join(d, "subjects.txt"),
                       [f"Important Update – {name}", f"Don't miss this – {name}"])
            save_lines(os.path.join(d, "done.txt"), [])
            save_lines(os.path.join(d, "list.txt"),
                       ["# Add email addresses here, one per line"])
            with open(os.path.join(d, "letters_html", "default.html"),
                      'w', encoding='utf-8') as f:
                f.write("<!DOCTYPE html><html><body style='font-family:Arial'>"
                        "<h2>Hello #NAME,</h2><p>Your email: #EMAIL</p>"
                        "</body></html>")
            with open(os.path.join(d, "letters_txt", "default.txt"),
                      'w', encoding='utf-8') as f:
                f.write("Hello #NAME,\n\nYour email: #EMAIL\n")
            return True, d
        except Exception as e:
            return False, str(e)

    def delete(self, name):
        d = self.get_dir(name)
        if not os.path.exists(d): return False, "Not found."
        try: shutil.rmtree(d); return True, "Deleted."
        except Exception as e: return False, str(e)

    def export(self, name):
        d = self.get_dir(name)
        if not os.path.exists(d): return False, "Campaign not found."
        out = os.path.join(BASE_DIR, f"campaign_{name}.zip")
        try:
            with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
                for root, _, files in os.walk(d):
                    for fn in files:
                        fp = os.path.join(root, fn)
                        zf.write(fp, os.path.relpath(fp, CAMPAIGNS_DIR))
            return True, out
        except Exception as e: return False, str(e)

    def import_zip(self, zip_path):
        zip_path = zip_path.strip().strip('"')
        if not os.path.exists(zip_path): return False, f"File not found: {zip_path}"
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                names = zf.namelist()
                if not names: return False, "Empty zip."
                cname = names[0].replace('\\', '/').split('/')[0]
                if not cname: return False, "Cannot determine campaign name."
                target = self.get_dir(cname)
                if os.path.exists(target):
                    cname = f"{cname}_imp_{int(time.time())}"
                tmp = os.path.join(CAMPAIGNS_DIR, "_tmp_import")
                os.makedirs(tmp, exist_ok=True)
                zf.extractall(tmp)
                src = os.path.join(tmp, names[0].replace('\\', '/').split('/')[0])
                shutil.move(src, self.get_dir(cname))
                shutil.rmtree(tmp, ignore_errors=True)
            return True, cname
        except Exception as e: return False, str(e)

    def duplicate(self, old, new):
        od, nd = self.get_dir(old), self.get_dir(new)
        if not os.path.exists(od): return False, "Source not found."
        if os.path.exists(nd):     return False, "Target already exists."
        try: shutil.copytree(od, nd); return True, "Copied."
        except Exception as e: return False, str(e)

    def show_manager(self):
        while True:
            clear()
            camps = self.list_campaigns()
            cprint(f"\n    {'='*62}", C)
            cprint(f"    BLASTWAVE CAMPAIGN MANAGER  v{VERSION}", C)
            cprint(f"    {'='*62}\n", C)
            if camps:
                cprint("    Available Campaigns:", W)
                for i, n in enumerate(camps, 1):
                    d  = self.get_dir(n)
                    sc = len(load_json(os.path.join(d, "config", "smtp_config.json")) or [])
                    lc = len(load_lines(os.path.join(d, "list.txt")))
                    dc = len(load_lines(os.path.join(d, "done.txt")))
                    cprint(f"    [{i:2d}] {C}{n:<28}{X} "
                           f"SMTP:{G}{sc}{X}  List:{G}{lc}{X}  Done:{D}{dc}{X}", W)
            else:
                cprint("    No campaigns yet. Press [N] to create one.", D)
            print(f"\n    {W}[N]{X} New   {W}[I]{X} Import   {W}[0]{X} Exit")
            if camps:
                print(f"    {W}[E]{X} Export  {W}[D]{X} Delete  {W}[C]{X} Copy")
                print(f"\n    Enter a number to open a campaign.")
            ch = safe_input("\n    Choice: ").strip().upper()
            if ch == '0': sys.exit(0)
            elif ch == 'N':
                n = re.sub(r'[^a-zA-Z0-9_\-]', '_',
                           safe_input("    Campaign name: ").strip())
                if n:
                    ok, r = self.create(n)
                    if ok: cprint(f"    [OK] Created: {r}", G); time.sleep(0.8); return n
                    else:  cprint(f"    [!] {r}", R); pause()
            elif ch == 'I':
                p = safe_input("    Path to zip: ").strip()
                ok, r = self.import_zip(p)
                if ok: cprint(f"    [OK] Imported as: {r}", G); time.sleep(0.8); return r
                else:  cprint(f"    [!] {r}", R); pause()
            elif ch == 'E' and camps:
                i = safe_int(safe_input("    Export #: "), 0) - 1
                if 0 <= i < len(camps):
                    ok, r = self.export(camps[i])
                    cprint(f"    {('[OK] '+r) if ok else ('[!] '+r)}", G if ok else R); pause()
            elif ch == 'D' and camps:
                i = safe_int(safe_input("    Delete #: "), 0) - 1
                if 0 <= i < len(camps):
                    if safe_input(f"    Delete '{camps[i]}'? (yes/n): ").lower() == 'yes':
                        ok, r = self.delete(camps[i])
                        cprint(f"    {r}", G if ok else R); pause()
            elif ch == 'C' and camps:
                i = safe_int(safe_input("    Copy #: "), 0) - 1
                if 0 <= i < len(camps):
                    nn = re.sub(r'[^a-zA-Z0-9_\-]', '_',
                                safe_input("    New name: ").strip())
                    if nn:
                        ok, r = self.duplicate(camps[i], nn)
                        cprint(f"    {r}", G if ok else R); pause()
            else:
                i = safe_int(ch, 0) - 1
                if 0 <= i < len(camps): return camps[i]

# ─── Tag replacement ──────────────────────────────────────────────────────────
def _load_elp(filename):
    return load_lines(os.path.join(ELP_DIR, filename)) or [""]

_ELP_TAGS   = _load_elp("random_tags.txt")
_ELP_PHONES = _load_elp("random_phone.txt")
_ELP_LOCS   = _load_elp("random_locations.txt")
_ELP_EMAILS = _load_elp("random_emailAdress.txt")

def replace_tags(text, email, extra=None):
    if not text: return ""
    user   = email.split('@')[0] if '@' in email else email
    domain = email.split('@')[1] if '@' in email else ""
    dom_s  = domain.split('.')[0] if domain else ""
    dom_c  = dom_s.capitalize()
    b64    = base64.b64encode(email.encode()).decode()
    dual64 = base64.b64encode(b64.encode()).decode()
    md5    = hashlib.md5(email.encode()).hexdigest()
    now    = datetime.now()
    tags = {
        '#EMAIL': email, '#USER': user, '#DOMAIN': domain,
        '#DOMs': dom_s, '#DOMC': dom_c,
        '#NAME': re.sub(r'[._+\-]', ' ', user).title(),
        '#BASE64EMAIL': b64, '#DUALBASE64': dual64, '#MD5': md5,
        '#RAND':   ''.join(random.choices(string.ascii_lowercase + string.digits, k=8)),
        '#ALPHA':  random.choice(string.ascii_letters),
        '#ALPHA3': ''.join(random.choices(string.ascii_letters, k=3)),
        '#ALPHA5': ''.join(random.choices(string.ascii_letters, k=5)),
        '#NUM':    str(random.randint(0, 9)),
        '#NUM3':   str(random.randint(100, 999)),
        '#NUM5':   str(random.randint(10000, 99999)),
        '#DATE':   now.strftime('%Y-%m-%d'),
        '#TIME':   now.strftime('%H:%M:%S'),
        '#TIMEZONE': now.strftime('%a, %d %b %Y %H:%M:%S'),
        '#RANDOMTAG':      random.choice(_ELP_TAGS),
        '#RANDOMPHONE':    random.choice(_ELP_PHONES),
        '#RANDOMLOCATION': random.choice(_ELP_LOCS),
        '#RANDOMEMAIL':    random.choice(_ELP_EMAILS),
    }
    if extra:
        for k, v in extra.items(): tags[f"#{k.upper()}"] = str(v)
    for tag, val in tags.items(): text = text.replace(tag, val)
    return text

# ─── BlastWave Core ───────────────────────────────────────────────────────────
class BlastWave:
    def __init__(self, campaign_name=None):
        self.mgr = CampaignManager()
        if campaign_name and self.mgr.exists(campaign_name):
            self.campaign_name = campaign_name
            self.campaign_dir  = self.mgr.get_dir(campaign_name)
        else:
            self.campaign_name = "default"
            self.mgr.create("default")
            self.campaign_dir = self.mgr.get_dir("default")

        self.cfg_dir  = os.path.join(self.campaign_dir, "config")
        self.html_dir = os.path.join(self.campaign_dir, "letters_html")
        self.txt_dir  = os.path.join(self.campaign_dir, "letters_txt")
        self.proxy_f  = os.path.join(self.campaign_dir, "proxies.txt")
        self.subj_f   = os.path.join(self.campaign_dir, "subjects.txt")
        self.done_f   = os.path.join(self.campaign_dir, "done.txt")
        self.attach_d = os.path.join(self.campaign_dir, "attachment")

        self.stop_ev    = threading.Event()
        self.done_lock  = threading.Lock()
        self.proxy_lock = threading.Lock()
        self.fail_log   = FailedLogManager(self.campaign_dir)
        self.load_config()

    # ── Config ────────────────────────────────────────────────────────────────
    def load_config(self):
        ec = load_json(os.path.join(self.cfg_dir, "email_config.json")) or {}
        self.email_cfg     = ec
        self.smtp_accounts = load_json(
            os.path.join(self.cfg_dir, "smtp_config.json")) or []

        self.from_name       = ec.get("fromName", "")
        self.subject         = ec.get("subject", "Update")
        self.reply_to        = ec.get("replyToEmail", "")
        self.delay_sec       = safe_float(ec.get("delaySec", 2), 2)
        self.threads         = max(1, safe_int(ec.get("threads", 5), 5))
        self.letter_type     = safe_int(ec.get("letterType", 1), 1)
        self.hdr_priority    = safe_int(ec.get("headerPriority", 2), 2)
        self.attach_on       = bool(safe_int(ec.get("attachment", 0), 0))
        self.rot_letters     = bool(safe_int(ec.get("rotateLetters", 1), 1))
        self.rot_subjects    = bool(safe_int(ec.get("rotateSubjects", 1), 1))
        self.proxy_on        = bool(safe_int(ec.get("proxyEnabled", 0), 0))
        self.auto_check_n    = max(10, safe_int(ec.get("autoCheckEvery", 100), 100))

        self.subjects     = load_lines(self.subj_f) or [self.subject]
        self.proxies      = load_lines(self.proxy_f)
        self.working_prox = list(self.proxies)

        os.makedirs(self.html_dir, exist_ok=True)
        os.makedirs(self.txt_dir,  exist_ok=True)

        self.html_letters = sorted(
            os.path.join(self.html_dir, f)
            for f in os.listdir(self.html_dir)
            if f.lower().endswith(('.html', '.htm')))
        self.txt_letters = sorted(
            os.path.join(self.txt_dir, f)
            for f in os.listdir(self.txt_dir)
            if f.lower().endswith('.txt'))

        self.extra_tags = {
            'timezone': ec.get('timezone', 'UTC'),
            'campaign': self.campaign_name,
        }

    # ── SMTP health check ─────────────────────────────────────────────────────
    def check_accounts(self, accounts=None, timeout=10):
        """
        Test every SMTP account. Returns (working_list, failed_list).
        failed_list items: (account_dict, error_code_string)
        """
        if accounts is None:
            accounts = self.smtp_accounts
        working, failed = [], []
        for acct in accounts:
            try:
                srv = connect_smtp(acct, timeout=timeout)
                srv.quit()
                working.append(acct)
            except smtplib.SMTPAuthenticationError as e:
                failed.append((acct, classify_smtp_error(e)))
            except Exception as e:
                failed.append((acct, classify_smtp_error(e)))
        return working, failed

    # ── Proxy health check ────────────────────────────────────────────────────
    def check_proxies(self, proxies=None):
        """
        Test each proxy. Returns (working_list, failed_list).
        """
        if proxies is None:
            proxies = self.proxies
        working, failed = [], []
        for p in proxies:
            ok, detail = test_proxy(p)
            if ok: working.append(p)
            else:  failed.append((p, detail))
        return working, failed

    # ── Auto health check (called every N sends) ──────────────────────────────
    def _auto_health_check(self, current_working, display):
        """
        Re-test all original SMTP accounts and proxies mid-campaign.
        Updates current_working list in place.
        Logs results to the live display.
        """
        display.add_health_event(
            f"{Y}Auto-check triggered ({self.auto_check_n} sends)…{X}")

        new_working, new_failed = self.check_accounts(self.smtp_accounts, timeout=8)

        # Update working list in place
        current_working.clear()
        current_working.extend(new_working)

        for acct, err in new_failed:
            display.add_health_event(
                f"{R}[SMTP-FAIL]{X} {acct.get('user','?')} – {err}")
            logger.warning(f"AUTO_CHECK SMTP_FAIL {acct.get('user','?')}: {err}")

        for acct in new_working:
            display.add_health_event(
                f"{G}[SMTP-OK]{X} {acct.get('user','?')}")

        if self.proxy_on and self.proxies:
            pw, pf = self.check_proxies(self.proxies)
            with self.proxy_lock:
                self.working_prox = pw
            for p, err in pf:
                short = p[:40]
                display.add_health_event(f"{R}[PROXY-FAIL]{X} {short} – {err}")
            display.add_health_event(
                f"{C}Proxies: {len(pw)} working, {len(pf)} failed{X}")

        display.add_health_event(
            f"{C}SMTP: {len(new_working)} working, {len(new_failed)} failed{X}")

    # ── Email composition ─────────────────────────────────────────────────────
    def _compose(self, account, to_email):
        subj = (random.choice(self.subjects)
                if self.rot_subjects and self.subjects else self.subject)
        subj = replace_tags(subj, to_email, self.extra_tags)

        from_addr = (account.get('fromEmail') or account.get('user') or '').strip()
        reply_to  = (self.reply_to or from_addr).strip()
        from_dom  = from_addr.split('@')[-1] if '@' in from_addr else 'mail.local'

        msg = MIMEMultipart('alternative')
        msg['Subject']      = subj
        msg['From']         = (f"{self.from_name} <{from_addr}>"
                                if self.from_name else from_addr)
        msg['To']           = to_email
        msg['Reply-To']     = reply_to
        msg['Date']         = datetime.now().strftime('%a, %d %b %Y %H:%M:%S +0000')
        msg['Message-ID']   = (f"<{random.getrandbits(64)}"
                                f".{int(time.time())}@{from_dom}>")
        msg['MIME-Version'] = '1.0'

        pri_map = {1: ('1', 'High'), 2: ('3', 'Normal'), 3: ('5', 'Low')}
        pn, ps  = pri_map.get(self.hdr_priority, ('3', 'Normal'))
        msg['X-Priority']        = pn
        msg['X-MSMail-Priority'] = ps
        msg['Importance']        = ps
        msg['X-Mailer']          = random.choice([
            'Microsoft Outlook 16.0.17928.20114',
            'Apple Mail 16.0', 'Thunderbird 115.0', 'Gmail'])

        lt = self.letter_type
        if lt == 2: lt = random.choice([0, 1])

        html_body = plain_body = ""

        if lt == 1:   # HTML
            pool = self.html_letters if self.rot_letters and self.html_letters \
                   else (self.html_letters[:1] if self.html_letters else [])
            path = random.choice(pool) if pool else \
                   os.path.join(self.html_dir, "default.html")
            try:
                with open(path, 'r', encoding='utf-8-sig') as f:
                    html_body = f.read()
            except Exception:
                html_body = ("<html><body><p>Hello #NAME,</p>"
                             "<p>Please see the update.</p></body></html>")
            html_body  = replace_tags(html_body, to_email, self.extra_tags)
            plain_body = re.sub(r'<[^>]+>', '', html_body)
            plain_body = re.sub(r'[ \t]+', ' ', plain_body)
            plain_body = re.sub(r'\n{3,}', '\n\n', plain_body).strip()
        else:          # Plain text
            pool = self.txt_letters if self.rot_letters and self.txt_letters \
                   else (self.txt_letters[:1] if self.txt_letters else [])
            path = random.choice(pool) if pool else \
                   os.path.join(self.txt_dir, "default.txt")
            try:
                with open(path, 'r', encoding='utf-8-sig') as f:
                    plain_body = f.read()
            except Exception:
                plain_body = "Hello #NAME,\n\nPlease see the update."
            plain_body = replace_tags(plain_body, to_email, self.extra_tags)

        msg.attach(MIMEText(plain_body or "Hello,", 'plain', 'utf-8'))
        if html_body:
            msg.attach(MIMEText(html_body, 'html', 'utf-8'))

        if self.attach_on and os.path.isdir(self.attach_d):
            self._add_attachments(msg)

        return msg, from_addr

    def _add_attachments(self, msg):
        allowed = {'.pdf','.doc','.docx','.xls','.xlsx',
                   '.txt','.png','.jpg','.jpeg','.gif','.zip'}
        skip    = {'README.txt','readme.txt','.DS_Store','Thumbs.db'}
        try:
            for fn in os.listdir(self.attach_d):
                if fn in skip or os.path.splitext(fn)[1].lower() not in allowed:
                    continue
                try:
                    with open(os.path.join(self.attach_d, fn), 'rb') as f:
                        data = f.read()
                    part = MIMEBase('application', 'octet-stream')
                    part.set_payload(data)
                    encoders.encode_base64(part)
                    part.add_header('Content-Disposition', 'attachment', filename=fn)
                    msg.attach(part)
                except Exception:
                    pass
        except Exception:
            pass

    # ── Main send engine ──────────────────────────────────────────────────────
    def send_campaign(self, list_file, resume=False):
        """
        Full sending engine:
        • Pre-send SMTP + proxy health check
        • One worker thread per working SMTP account
        • Workers share a queue; delay is per-worker (others keep sending)
        • Auto health check every N sends (configurable)
        • Full error codes on dashboard and in fail logs
        • Thread-safe done.txt writes
        """
        # Load list
        emails = load_lines(list_file)
        if not emails:
            cprint("    [!] Email list is empty.", R); pause(); return

        if resume:
            done   = set(load_lines(self.done_f))
            emails = [e for e in emails if e not in done]
            if not emails:
                cprint("    [!] All emails already sent (done.txt).", Y)
                pause(); return

        # Validate email format
        valid  = [e for e in emails
                  if re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', e)]
        skipped = len(emails) - len(valid)
        if skipped:
            cprint(f"    {Y}[!] Skipping {skipped} invalid address(es).{X}", Y)
        emails = valid
        if not emails:
            cprint("    [!] No valid email addresses found.", R); pause(); return

        if not self.smtp_accounts:
            cprint("    [!] No SMTP accounts configured.", R); pause(); return

        # ── Pre-send SMTP check ───────────────────────────────────────────────
        clear()
        cprint(f"\n    {'='*62}", C)
        cprint(f"    PRE-SEND HEALTH CHECK", C)
        cprint(f"    {'='*62}\n", C)
        cprint(f"    Checking {len(self.smtp_accounts)} SMTP account(s)…\n", W)

        working, failed_accts = self.check_accounts()

        for acct, err in failed_accts:
            cprint(f"    {R}[SKIP]{X} {acct.get('user','?'):<40} {err}", R)
            logger.warning(f"PRE_CHECK SKIP {acct.get('user','?')}: {err}")
        for acct in working:
            cprint(f"    {G}[OK]{X}   {acct.get('user','?')}", G)

        if not working:
            cprint(f"\n    {R}[!] No working SMTP accounts. Fix credentials first.{X}", R)
            pause(); return

        if failed_accts:
            cprint(f"\n    {Y}[!] {len(failed_accts)} account(s) skipped. "
                   f"Sending with {len(working)}.{X}", Y)

        # ── Pre-send proxy check ──────────────────────────────────────────────
        if self.proxy_on and self.proxies:
            cprint(f"\n    Checking {len(self.proxies)} proxy/proxies…\n", W)
            pw, pf = self.check_proxies()
            self.working_prox = pw
            for p, err in pf:
                cprint(f"    {R}[PROXY-FAIL]{X} {p[:50]} – {err}", R)
            for p in pw:
                cprint(f"    {G}[PROXY-OK]{X}  {p[:60]}", G)
            if not pw:
                cprint(f"    {Y}[!] No working proxies. Sending direct.{X}", Y)
                self.proxy_on = False
            else:
                cprint(f"\n    {G}{len(pw)} working proxies.{X}", G)
        elif self.proxy_on:
            cprint(f"    {Y}[!] Proxy enabled but proxies.txt is empty.{X}", Y)
            self.proxy_on = False

        time.sleep(1.5)

        # ── Setup ─────────────────────────────────────────────────────────────
        self.stop_ev.clear()
        display  = LiveSendDisplay(len(emails))
        queue    = Queue()
        for e in emails: queue.put(e)

        # Shared counters for auto-check trigger
        send_counter      = [0]
        send_counter_lock = threading.Lock()
        check_lock        = threading.Lock()   # only one thread does the check

        # ── Worker ────────────────────────────────────────────────────────────
        def worker(account):
            """
            One worker per SMTP account.
            Pulls from shared queue. Delay is local to this worker so other
            accounts keep sending while this one waits.
            """
            # Proxy rotation index for this worker (round-robin within worker)
            proxy_idx = [0]

            def get_proxy():
                if not self.proxy_on:
                    return None
                with self.proxy_lock:
                    if not self.working_prox:
                        return None
                    p = self.working_prox[proxy_idx[0] % len(self.working_prox)]
                    proxy_idx[0] += 1
                    return p

            while not self.stop_ev.is_set():
                try:
                    email = queue.get_nowait()
                except Empty:
                    break

                proxy    = get_proxy()
                success  = False
                last_err = "No working accounts"

                # Try primary account first, then fall back to others
                account_order = [account] + [a for a in working if a is not account]

                for acct in account_order:
                    if self.stop_ev.is_set(): break
                    try:
                        msg, from_addr = self._compose(acct, email)
                        srv = connect_smtp(acct, proxy, timeout=15)
                        srv.sendmail(from_addr, [email], msg.as_string())
                        try: srv.quit()
                        except Exception: pass

                        display.update(email, acct.get('user','?'), proxy, True)
                        with self.done_lock:
                            with open(self.done_f, 'a', encoding='utf-8') as df:
                                df.write(email + "\n")
                        logger.info(f"SENT to={email} via={acct.get('user','?')} "
                                    f"proxy={proxy or 'direct'}")
                        success = True

                        # Increment counter and trigger auto-check if needed
                        with send_counter_lock:
                            send_counter[0] += 1
                            do_check = (send_counter[0] % self.auto_check_n == 0)

                        if do_check:
                            with check_lock:
                                # Only one thread runs the check
                                if send_counter[0] % self.auto_check_n == 0:
                                    self._auto_health_check(working, display)
                        break

                    except smtplib.SMTPAuthenticationError as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"AUTH_FAIL acct={acct.get('user','?')} "
                                       f"to={email}: {last_err}")
                        # Auth fail on this account → try next account
                        continue

                    except smtplib.SMTPRecipientsRefused:
                        last_err = "550 RECIPIENT-REFUSED"
                        display.update(email, acct.get('user','?'), proxy,
                                       False, last_err)
                        with self.done_lock:
                            with open(self.done_f, 'a', encoding='utf-8') as df:
                                df.write(email + "\n")
                        logger.warning(f"BAD_ADDR to={email}")
                        success = True   # processed – don't retry
                        break

                    except smtplib.SMTPSenderRefused as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"SENDER_REFUSED {acct.get('user','?')}: "
                                       f"{last_err}")
                        continue

                    except smtplib.SMTPDataError as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"DATA_ERR to={email}: {last_err}")
                        # Rate-limit / quota → stop using this account for now
                        if '421' in last_err or '452' in last_err:
                            break
                        continue

                    except smtplib.SMTPServerDisconnected as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"DISCONNECTED {acct.get('user','?')}: "
                                       f"{last_err}")
                        continue

                    except smtplib.SMTPException as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"SMTP_ERR to={email}: {last_err}")
                        continue

                    except (socket.timeout, ConnectionError, OSError) as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"CONN_ERR {acct.get('user','?')} "
                                       f"to={email}: {last_err}")
                        # Remove dead proxy from rotation
                        if proxy:
                            with self.proxy_lock:
                                try: self.working_prox.remove(proxy)
                                except ValueError: pass
                            proxy = get_proxy()   # try a different proxy
                        continue

                    except Exception as e:
                        last_err = classify_smtp_error(e)
                        logger.warning(f"UNEXPECTED to={email}: {last_err}")
                        continue

                if not success:
                    display.update(email, "FAILED", proxy, False, last_err)
                    self.fail_log.log_failure(
                        email,
                        [a.get('user','?') for a in working],
                        proxy, last_err)
                    logger.error(f"FAILED to={email}: {last_err}")

                queue.task_done()

                # Per-worker delay: other workers keep sending during this sleep
                if self.delay_sec > 0:
                    time.sleep(self.delay_sec)

        # ── Launch threads ────────────────────────────────────────────────────
        threads = [
            threading.Thread(target=worker, args=(acct,), daemon=True)
            for acct in working
        ]
        for t in threads: t.start()

        try:
            while any(t.is_alive() for t in threads):
                time.sleep(0.4)
        except KeyboardInterrupt:
            self.stop_ev.set()
            cprint("\n\n    [!] Stopped by user. Progress saved in done.txt.", Y)

        display.finalize()
        pause()

    def send_campaign_from_list(self, emails, tag="custom"):
        tmp = os.path.join(self.campaign_dir, f"_tmp_{tag}.txt")
        save_lines(tmp, emails)
        self.send_campaign(tmp)
        try: os.remove(tmp)
        except Exception: pass

    # ── Dashboard ─────────────────────────────────────────────────────────────
    def _list_files(self):
        skip = {'done.txt', 'proxies.txt', 'subjects.txt'}
        try:
            return sorted(f for f in os.listdir(self.campaign_dir)
                          if f.endswith('.txt') and f not in skip
                          and not f.startswith('_tmp_'))
        except Exception:
            return []

    def show_dashboard(self):
        while True:
            clear()
            lt_label = {0: "Text", 1: "HTML", 2: "Mix"}.get(self.letter_type, "?")
            smtp_cnt = len(self.smtp_accounts)
            prx_cnt  = len(self.proxies)

            cprint(f"\n    {'='*67}", W)
            cprint(f"    BLASTWAVE v{VERSION}  |  Campaign: {C}{self.campaign_name}{X}", W)
            cprint(f"    {'='*67}", W)
            cprint(
                f"    SMTP:{G}{smtp_cnt}{X}  "
                f"HTML:{G}{len(self.html_letters)}{X}  "
                f"TXT:{G}{len(self.txt_letters)}{X}  "
                f"Subj:{G}{len(self.subjects)}{X}  "
                f"Mode:{Y}{lt_label}{X}  "
                f"Delay:{Y}{self.delay_sec}s{X}  "
                f"Proxy:{(G+'ON' if self.proxy_on else D+'OFF')}{X}"
                f"({prx_cnt})  "
                f"AutoChk:{Y}{self.auto_check_n}{X}", W)

            print(f"\n    {B}[1]{X} Start Campaign    "
                  f"{B}[2]{X} Test Email       "
                  f"{B}[3]{X} Resume")
            print(f"    {W}[4]{X} Manage SMTP       "
                  f"{W}[5]{X} Manage Subjects  "
                  f"{W}[6]{X} Manage Letters")
            print(f"    {W}[7]{X} Manage Proxies    "
                  f"{W}[8]{X} Edit Settings    "
                  f"{W}[9]{X} Switch Campaign")
            print(f"    {W}[10]{X} Check SMTP Now    "
                  f"{W}[11]{X} Check Proxies Now "
                  f"{W}[14]{X} Failed Logs")
            print(f"    {W}[0]{X} Exit")

            ch = safe_input("\n    Choice: ").strip()

            if ch == '0':
                sys.exit(0)

            elif ch == '1':
                files = self._list_files()
                if not files:
                    cprint("    [!] No list files found in campaign folder.", R)
                    pause(); continue
                for i, f in enumerate(files, 1):
                    n = len(load_lines(os.path.join(self.campaign_dir, f)))
                    print(f"    [{i}] {f}  ({n} emails)")
                sel = safe_int(safe_input("    Select list #: "), 1) - 1
                if 0 <= sel < len(files):
                    self.send_campaign(
                        os.path.join(self.campaign_dir, files[sel]))

            elif ch == '2':
                email = safe_input("    Test email address: ").strip()
                if email:
                    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
                        cprint("    [!] Invalid email address.", R); pause()
                    else:
                        self.send_campaign_from_list([email], "Test_Send")

            elif ch == '3':
                files = self._list_files()
                if not files:
                    cprint("    [!] No list files found.", R); pause(); continue
                for i, f in enumerate(files, 1): print(f"    [{i}] {f}")
                sel = safe_int(safe_input("    Select list to resume: "), 1) - 1
                if 0 <= sel < len(files):
                    self.send_campaign(
                        os.path.join(self.campaign_dir, files[sel]),
                        resume=True)

            elif ch == '4':
                open_in_editor(os.path.join(self.cfg_dir, "smtp_config.json"))
                self.load_config()

            elif ch == '5':
                open_in_editor(self.subj_f); self.load_config()

            elif ch == '6':
                cprint("\n    [H] HTML Letters  [T] TXT Letters  [0] Back", W)
                lch = safe_input("    Choice: ").strip().upper()
                if lch == 'H': open_in_browser(self.html_dir)
                elif lch == 'T': open_in_browser(self.txt_dir)

            elif ch == '7':
                open_in_editor(self.proxy_f); self.load_config()

            elif ch == '8':
                open_in_editor(os.path.join(self.cfg_dir, "email_config.json"))
                self.load_config()

            elif ch == '9':
                nc = self.mgr.show_manager()
                if nc: self.__init__(nc)

            elif ch == '10':
                clear()
                cprint(f"\n    Checking {len(self.smtp_accounts)} SMTP account(s)…\n", C)
                working, failed_accts = self.check_accounts()
                for acct, err in failed_accts:
                    cprint(f"    {R}[FAIL]{X} {acct.get('user','?'):<40} {err}", R)
                for acct in working:
                    cprint(f"    {G}[OK]{X}   {acct.get('user','?')}", G)
                cprint(f"\n    Working: {len(working)}  Failed: {len(failed_accts)}", W)
                pause()

            elif ch == '11':
                clear()
                cprint(f"\n    Checking {len(self.proxies)} proxy/proxies…\n", C)
                if not self.proxies:
                    cprint("    [!] No proxies configured.", Y)
                else:
                    pw, pf = self.check_proxies()
                    for p, err in pf:
                        cprint(f"    {R}[FAIL]{X} {p[:55]} – {err}", R)
                    for p in pw:
                        cprint(f"    {G}[OK]{X}   {p[:60]}", G)
                    cprint(f"\n    Working: {len(pw)}  Failed: {len(pf)}", W)
                    self.working_prox = pw
                pause()

            elif ch == '14':
                self.fail_log.show_interactive(self)

# ─── Entry point ──────────────────────────────────────────────────────────────
def main():
    mgr    = CampaignManager()
    chosen = mgr.show_manager()
    if chosen:
        bw = BlastWave(chosen)
        bw.show_dashboard()

if __name__ == "__main__":
    main()
