"""An embedded transactional sandbox and a single-resource HTTP CAS adapter."""

import hashlib
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .model import Conflict, Principal, ToolPolicy, UnknownEffect, canonical
from .store import Store


class MemoryTool:
    """SQLite-backed local mutation tool. Compare and effect share a transaction."""

    def __init__(self, store: Store, policy: ToolPolicy):
        self.store = store
        self.policy = policy

    def version(self, principal: Principal, resource: str, timeout: float) -> str | None:
        result = self.store.read_resource(principal.tenant, resource)
        return result.version if result else None

    def enforceable(self, target: str, manifest: dict[str, str]) -> bool:
        return target in manifest

    def apply(self, principal: Principal, run: str, args: dict, manifest: dict[str, str],
              key: str, deadline: float, approval_digest: str | None) -> dict:
        return self.store.apply_local(principal, run, args, manifest, key, deadline, approval_digest)

    def original(self, principal: Principal, run: str, args: dict, key: str, deadline: float) -> dict:
        return self.store.apply_local(principal, run, args, {}, key, deadline, None, shadow=True)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ETagTool:
    """Fixed administrator-configured resources, one strong ETag at apply."""

    def __init__(self, policy: ToolPolicy, urls: dict[str, str], *, conflict_409: bool = False,
                 headers: dict[str, str] | None = None, content_hash: bool = False):
        """`content_hash` versions ETag-less resources by body digest: enough to see drift, never to write."""
        for url in urls.values():
            fixed_url(url)
        self.policy = policy
        self.urls = dict(urls)
        self.headers = {key: value for key, value in (headers or {}).items()
                        if key.lower() not in {"content-type", "if-match", "idempotency-key"}}
        self.conflicts = {412, 409} if conflict_409 else {412}
        self.content_hash = content_hash
        self.opener = build_opener(_NoRedirect())

    def version(self, principal: Principal, resource: str, timeout: float) -> str | None:
        if resource not in self.urls:
            return None
        with self.opener.open(Request(self.urls[resource], headers=self.headers), timeout=timeout) as response:
            tag = response.headers.get("ETag", "").strip()
            if _strong_tag(tag):
                return tag
            return content_version(response.read(MAX_HASHED_BODY + 1)) if self.content_hash else None

    def enforceable(self, target: str, manifest: dict[str, str]) -> bool:
        return (target in self.urls and set(manifest) == {target} and _strong_tag(manifest[target]))

    def apply(self, principal: Principal, run: str, args: dict, manifest: dict[str, str],
              key: str, deadline: float, approval_digest: str | None) -> dict:
        if not self.enforceable(args["target"], manifest):
            raise Conflict("The HTTP adapter cannot enforce every dependency")
        return self._put(args, key, deadline, manifest[args["target"]])

    def original(self, principal: Principal, run: str, args: dict, key: str, deadline: float) -> dict:
        return self._put(args, key, deadline, None)

    def _put(self, args: dict, key: str, deadline: float, version: str | None) -> dict:
        timeout = deadline - monotonic()
        if timeout <= 0 or args["target"] not in self.urls:
            raise Conflict("No eligible dispatch within deadline")
        headers = {**self.headers, "Content-Type": "application/json", "Idempotency-Key": key}
        if version is not None:
            headers["If-Match"] = version
        request = Request(self.urls[args["target"]], canonical({"value": args["value"]}), headers, method="PUT")
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if response.status not in {200, 201, 204}:
                    raise UnknownEffect("Upstream did not confirm an applied mutation")
                return {"target": args["target"], "http_status": response.status, "version": response.headers.get("ETag")}
        except HTTPError as error:
            with error:
                if version is not None and error.code in self.conflicts:
                    raise Conflict("Upstream rejected the version precondition") from error
                raise UnknownEffect("Upstream did not confirm an applied mutation") from error
        except OSError as error:
            raise UnknownEffect("Mutation outcome is unavailable") from error


LOOPBACK = {"127.0.0.1", "localhost", "::1"}
MAX_HASHED_BODY = 1 << 20


def fixed_url(url: str) -> str:
    parsed = urlsplit(url)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.fragment
            or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in LOOPBACK))):
        raise ValueError("Upstream URLs must be HTTPS, or HTTP on a loopback address")
    return url


def content_version(body: bytes) -> str | None:
    """A drift token for unversioned bodies. Oversized bodies get none rather than a partial hash."""
    return None if len(body) > MAX_HASHED_BODY else "sha256:" + hashlib.sha256(body).hexdigest()


def _strong_tag(value: str) -> bool:
    return len(value) >= 2 and value.startswith('"') and value.endswith('"') and all(
        0x21 <= ord(character) <= 0xFF and ord(character) not in {0x22, 0x7F}
        for character in value[1:-1]
    )
