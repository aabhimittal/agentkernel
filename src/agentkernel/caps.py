"""What an agent may touch."""
import posixpath

from .store import canon

class Denied(Exception): pass

def norm(path):
    """Absolute path with no '..', doubled or trailing slash. None if it is relative."""
    return "/" + posixpath.normpath(path).lstrip("/") if path.startswith("/") else None

def under(path, scope):
    return None not in (path, scope) and (path == scope or path.startswith(scope.rstrip("/") + "/"))

def allowed(caps, op, target):
    if op.startswith("fs:"):
        return any(c["op"] == op and under(norm(target), norm(c["scope"])) for c in caps)
    return any(c["op"] == op and c["scope"] == target for c in caps)

def attenuate(parent, child):
    for c in child:
        if not allowed(parent, c["op"], c["scope"]): raise Denied("escalation " + canon(c))
    return child
