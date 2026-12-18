"""Scan text for things that should not leave a machine, before it is sent anywhere.

Built-in patterns are generic. Your own private words go in a file of yours,
which this tool reads and never ships:

  {"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
"""
import json, re

GENERIC = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("secret_assignment", re.compile(r"(?i)\b(?:api[_-]?key|secret|password|passwd|pwd|token)\b\s*[:=]\s*"
                                     r"(?:\"(?![$<{%])[^\"\s]{8,}\"|'(?![$<{%])[^'\s]{8,}'|[A-Za-z0-9/+_\-]{16,})")),
    ("home_path", re.compile(r"(?:/Users|/home)/[A-Za-z0-9._-]+/")),
    ("windows_home_path", re.compile(r"\b[A-Za-z]:\\Users\\[^\\\s]+\\")),
    ("private_ipv4", re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]
ALLOWED_EMAIL = re.compile(r"(?i)@(?:users\.noreply\.github\.com|example\.(?:com|org|net|invalid))$|^noreply@")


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
                hits.append({"file": name, "line": n, "kind": kind, "match": mask(m.group(0))})
    return hits
