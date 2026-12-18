"""Scan text for things that should not leave a machine, before it is sent anywhere.

Built-in patterns are generic. Your own private words go in a file of yours,
which this tool reads and never ships:

  {"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
"""
import ipaddress, json, re

# A name that holds one of these words, alone or inside a longer name such as
# client_secret, GITHUB_TOKEN or db.password. A bare "key" is not one of them:
# it names too many things that are not secrets.
SECRET_NAME = (r"(?<![A-Za-z0-9])[A-Za-z0-9_.-]*?"
               r"(?:api[_-]?key|access[_-]?key|private[_-]?key|secret|password|passwd|pwd|token)[A-Za-z0-9_.-]*")
# The value: in quotes, 8 or more characters with no space and not a reference
# such as ${X} or <X> (the value ends at the next quote of its kind, even one after
# a backslash); without quotes, 16 or more letters, digits and / + _ - =, the first
# of them not =, so that ":=" is never read as ":" and a value that starts with "=".
SECRET_VALUE = r"(?:\"(?![$<{%])[^\"\s]{8,}\"|'(?![$<{%])[^'\s]{8,}'|[A-Za-z0-9/+_-][A-Za-z0-9/+_=-]{15,})"

GENERIC = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("json_web_token", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("secret_assignment", re.compile(r"(?i)" + SECRET_NAME + r"[\"']?\s*(?::=|=>|[:=])\s*" + SECRET_VALUE)),
    ("home_path", re.compile(r"(?:/Users|/home)/[A-Za-z0-9._-]+/")),
    # Any letter case, as Windows reads it. The user folder may hold spaces
    # ("C:\Users\First Last\"), never a tab or a line break.
    ("windows_home_path", re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\t\r\n]+\\")),
    # 10/8, 172.16/12, 192.168/16, and 100.64/10 (shared address space, which some private networks use).
    ("private_ipv4", re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])"
                                r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b")),
    # fc00::/7, the unique local range: any run of hex digits, colons and dots (an address may
    # end in a dotted IPv4 part) that starts fc or fd and that Python reads as an IPv6 address
    # in that range (checked in scan_text).
    ("private_ipv6", re.compile(r"(?i)(?<![0-9a-f:.])f[cd][0-9a-f]{2}:[0-9a-f:.]*")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]
# Let through: GitHub's no-reply addresses, noreply@ and no-reply@ at any domain,
# and the example domains of RFC 2606.
ALLOWED_EMAIL = re.compile(r"(?i)@(?:users\.noreply\.github\.com|example\.(?:com|org|net|invalid))$|^no-?reply@")


def unique_local_ipv6(text):
    """True when text is an IPv6 address in fc00::/7: as it stands, without the colons and
    dots a sentence may leave at its end, or up to its first dot."""
    for t in (text, text.rstrip(":."), text.split(".")[0].rstrip(":")):
        try:
            return ipaddress.IPv6Address(t) in ipaddress.IPv6Network("fc00::/7")
        except ValueError:
            continue
    return False


def load_config(path):
    """The private word list: {"literals": [...], "regexes": [...]}. A list that cannot
    be read stops with a ValueError that names the file."""
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except OSError as e:
        raise ValueError("--config %s could not be read (%s)" % (path, e.strerror or e))
    except ValueError as e:
        raise ValueError("--config %s is not valid JSON (%s)" % (path, e))
    if not isinstance(cfg, dict):
        raise ValueError('--config %s must be a JSON object with "literals" and "regexes" lists' % path)
    for field in ("literals", "regexes"):
        v = cfg.get(field, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError('--config %s: "%s" must be a list of strings' % (path, field))
    pats = [("private_word", re.compile(re.escape(w), re.I)) for w in cfg.get("literals", []) if w]
    for r in cfg.get("regexes", []):
        if not r:
            continue
        try:
            pats.append(("private_pattern", re.compile(r)))
        except re.error as e:
            raise ValueError("--config %s: the pattern %r does not compile (%s)" % (path, r, e))
    return pats


def mask(s):
    """Show enough to find the hit, never the whole of it: the first and last two
    characters of a long hit, only the first character of a short one."""
    if len(s) < 16:
        return s[:1] + "*" * (len(s) - 1)
    return s[:2] + "*" * (len(s) - 4) + s[-2:]


def scan_text(text, extra=(), name="<text>"):
    """Return a list of hits: {file, line, kind, match (masked)}."""
    hits = []
    for n, line in enumerate(text.split("\n"), 1):
        for kind, pat in list(GENERIC) + list(extra):
            for m in pat.finditer(line):
                if kind == "email_address" and ALLOWED_EMAIL.search(m.group(0)):
                    continue
                if kind == "private_ipv6" and not unique_local_ipv6(m.group(0)):
                    continue
                hits.append({"file": name, "line": n, "kind": kind, "match": mask(m.group(0))})
    return hits
