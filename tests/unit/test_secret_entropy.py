"""Unit tests for the hardened entropy and signature secret scanner."""

from scripts.ci.secret_entropy import scan_tree, shannon_entropy


def test_entropy_distinguishes_random_from_text():
    random_token = "k9F2mPqLx7RtVbN3wZc8YsA1uD4eH6gJ"
    natural = "this is a normal sentence with words"
    assert shannon_entropy(random_token) > shannon_entropy(natural)
    assert shannon_entropy(random_token) >= 3.7


def test_scan_finds_high_entropy_secret(tmp_path):
    f = tmp_path / "config.py"
    f.write_text(
        'TOKEN = "k9F2mPqLx7RtVbN3wZc8YsA1uD4eH6gJ0aB2cD4eF6"\n',
        encoding="utf-8",
    )
    findings = scan_tree(tmp_path, threshold=3.7, min_len=20)
    assert any("config.py" in fr["path"] for fr in findings)
    assert findings[0]["entropy"] >= 3.7


def test_scan_ignores_benign_text(tmp_path):
    f = tmp_path / "notes.md"
    f.write_text(
        "The quick brown fox jumps over the lazy dog repeatedly in the demo.\n"
        "review_token = abcdef0123456789abcdef0123456789\n",
        encoding="utf-8",
    )
    findings = scan_tree(tmp_path, threshold=3.7, min_len=20)
    assert findings == []


def test_scan_ignores_short_tokens(tmp_path):
    f = tmp_path / "x.py"
    f.write_text('short = "abc123"\n', encoding="utf-8")
    assert scan_tree(tmp_path, threshold=3.7, min_len=20) == []


def test_scan_ignores_thekey_runtime_state(tmp_path):
    runtime = tmp_path / ".thekey"
    runtime.mkdir()
    (runtime / "generated.json").write_text(
        '{"generated": "k9F2mPqLx7RtVbN3wZc8YsA1uD4eH6gJz"}',
        encoding="utf-8",
    )
    assert scan_tree(tmp_path, threshold=3.7, min_len=20) == []


def test_long_minified_line_with_distant_benign_word_does_not_mask_secret(tmp_path):
    f = tmp_path / "bundle.json"
    # Distant "example" >200 chars away must NEVER mask a leaked high-entropy secret.
    filler = "a" * 240
    f.write_text(
        f'{{"note":"example","pad":"{filler}","leak":"k9F2mPqLx7RtVbN3wZc8YsA1uD4eH6gJ0aB2cD4eF6"}}\n',
        encoding="utf-8",
    )
    findings = scan_tree(tmp_path, threshold=4.3, min_len=20)
    assert any("bundle.json" in fr["path"] for fr in findings)


def test_html_saved_export_detects_jwt_session_token_and_ip_but_allows_redacted(tmp_path):
    dirty = tmp_path / "dirty.html"
    fake_jwt = (
        "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiJ1c2VyXzEyMzQ1NiJ9."
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    dirty.write_text(
        f'<script id="client-bootstrap">{{"note":"placeholder"," filler":"{"x"*200}",'
        f'"accessToken":"{fake_jwt}","sessionToken":"s9K2mPqLx7RtVbN3wZc8YsA1uD4eH6gJ",'
        f'"cfConnectingIp":"198.51.100.42"}}</script>\n',
        encoding="utf-8",
    )
    dirty_hits = scan_tree(tmp_path, threshold=4.3, min_len=20)
    kinds = {h["kind"] for h in dirty_hits}
    assert "jwt" in kinds
    assert "credential-field:accessToken" in kinds
    assert "credential-field:sessionToken" in kinds
    assert "credential-field:cfConnectingIp" in kinds

    dirty.unlink()
    clean = tmp_path / "clean.html"
    clean.write_text(
        '<link href="https://chatgpt.com/cdn/assets/f025431a-mz1abcde12345.js">'
        '<script id="client-bootstrap">{"accessToken":"[REDACTED]","sessionToken":"[REDACTED]",'
        '"cfConnectingIp":"[REDACTED]"}</script>\n',
        encoding="utf-8",
    )
    assert scan_tree(tmp_path, threshold=4.3, min_len=20) == []
