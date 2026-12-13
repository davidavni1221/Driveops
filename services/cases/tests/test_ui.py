"""The UI is served by Cases as static files (spec §4)."""

import re

import pytest

from app.main import STATIC


def test_root_redirects_to_the_ui(anonymous):
    response = anonymous.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/ui/"


@pytest.mark.parametrize(
    ("path", "kind"),
    [("/ui/", "text/html"), ("/ui/app.js", "javascript"), ("/ui/style.css", "text/css")],
)
def test_ui_files_are_served_without_login(anonymous, path, kind):
    """The page itself holds no data, so it loads before login; the APIs need the cookie."""
    response = anonymous.get(path)
    assert response.status_code == 200
    assert kind in response.headers["content-type"]


@pytest.mark.parametrize("path", ["/ui/", "/ui/app.js", "/ui/style.css"])
def test_ui_files_are_checked_for_changes_on_every_load(anonymous, path):
    """After a deploy the browser must pick up the new app.js without a hard refresh."""
    response = anonymous.get(path)
    assert response.headers["cache-control"] == "no-cache"
    # An unchanged file costs only a 304, not the whole file.
    again = anonymous.get(path, headers={"if-none-match": response.headers["etag"]})
    assert again.status_code == 304


def test_page_loads_its_script_and_style(anonymous):
    html = anonymous.get("/ui/").text
    assert 'src="app.js"' in html
    assert 'href="style.css"' in html


def test_ui_never_uses_inner_html():
    """Logs and tickets are outside text: they must go on the page as text, never as HTML."""
    code = re.sub(r"//.*", "", (STATIC / "app.js").read_text())
    assert "innerHTML" not in code
    assert "outerHTML" not in code
    assert "insertAdjacentHTML" not in code


def test_style_loads_nothing_from_the_network():
    """No web fonts or remote images: the demo must look the same offline."""
    css = (STATIC / "style.css").read_text()
    assert "@import" not in css
    assert "url(" not in css


def test_ui_calls_only_cases_endpoints():
    """Only Cases is exposed: the UI must not call other services directly."""
    code = (STATIC / "app.js").read_text()
    assert "http://" not in code
    assert "https://" not in code


def test_copy_reply_works_without_https(anonymous):
    """The demo is served over plain HTTP, where navigator.clipboard does not exist."""
    script = anonymous.get("/ui/app.js").text
    assert 'execCommand("copy")' in script
    assert 'copyButton("Copy reply", o.reply_draft)' in script
    assert "navigator.clipboard?." not in script  # the old silent no-op
