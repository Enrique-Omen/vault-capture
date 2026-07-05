"""Tests for url_utils — run: venv/bin/python -m pytest test_url_utils.py (or plain python)."""
from url_utils import normalize_url, detect_platform, dedup_key


def test_strip_tracking_and_fragment():
    a = normalize_url("https://example.com/post?utm_source=x&id=5#frag")
    assert a == "https://example.com/post?id=5"


def test_host_alias_twitter_to_x():
    a = normalize_url("https://twitter.com/user/status/123?s=20")
    assert a == "https://x.com/user/status/123"


def test_youtu_be_expands():
    a = normalize_url("https://youtu.be/abc123?si=track")
    assert a == "https://youtube.com/watch?v=abc123"


def test_platform_detection():
    assert detect_platform("https://x.com/a/status/1") == "x"
    assert detect_platform("https://www.reddit.com/r/x/comments/1/y") == "reddit"
    assert detect_platform("https://youtu.be/abc") == "youtube"
    assert detect_platform("https://www.instagram.com/p/abc") == "instagram"
    assert detect_platform("https://vm.tiktok.com/abc") == "tiktok"
    assert detect_platform("https://blog.example.com/post") == "web"


def test_dedup_stable_across_tracking_and_host():
    assert dedup_key("https://twitter.com/u/status/1?s=20") == dedup_key("https://x.com/u/status/1")


if __name__ == "__main__":
    import traceback
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception:
            failed += 1
            print(f"FAIL {fn.__name__}")
            traceback.print_exc()
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    raise SystemExit(1 if failed else 0)
