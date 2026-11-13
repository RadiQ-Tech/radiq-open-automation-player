"""The User Guide in English and Kiswahili (no engine needed): the same pages in the same order, every link
between pages goes somewhere, the HTML is well formed, the menu paths in the English pages are in the
Kiswahili ones too (the menus keep their English names), and the guide window switches language, searches
in it and remembers the choice.

    python tools/guide_test.py
"""
import os
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "window"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from e2e_test import check  # noqa: E402


class Balance(HTMLParser):
    VOID = {"br", "hr", "img"}

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"</{tag}> after {self.stack[-3:]}")
        else:
            self.stack.pop()


def balanced(body):
    parser = Balance()
    parser.feed(body)
    return parser.errors + ([f"left open: {parser.stack}"] if parser.stack else [])


def main():
    import theme
    theme.use("dark")
    from PyQt6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    import help_windows as hw
    results = []
    en, sw = hw.GUIDES["en"][3], hw.GUIDES["sw"][3]
    results.append(check("both languages have the same pages in the same order", [p[0] for p in en] == [p[0] for p in sw],
                         ([p[0] for p in en], [p[0] for p in sw])))
    ids = {p[0] for p in en}
    broken = [(lang, pid, link) for lang, pages in (("en", en), ("sw", sw)) for pid, _, body in pages
              for link in re.findall(r'href="page:([a-z]+)"', body) if link not in ids]
    results.append(check("every link between pages goes to a page", not broken, broken))
    bad = [(lang, pid, errors) for lang, pages in (("en", en), ("sw", sw)) for pid, _, body in pages if (errors := balanced(body))]
    results.append(check("the HTML of every page is well formed", not bad, bad))
    menus = lambda body: set(re.findall(r"<i>([^<]*›[^<]*)</i>", body))
    missing = [(pid, sorted(menus(e) - menus(s))) for (pid, _, e), (_, _, s) in zip(en, sw) if menus(e) - menus(s)]
    results.append(check("the menu paths (in English) are in the Kiswahili pages too", not missing, missing))
    same = [pid for (pid, _, e), (_, _, s) in zip(en, sw) if e == s]
    results.append(check("each Kiswahili page is written in Kiswahili (not a copy)", not same and all(len(s) > 0.7 * len(e) for (_, _, e), (_, _, s) in zip(en, sw)), same))

    class Window:
        def __init__(self):
            self.window_settings = {"theme": "dark", "guide_language": "en"}
            self.saved = []

        def save_window_settings(self, settings):
            self.window_settings = dict(settings)
            self.saved.append(settings["guide_language"])

    class Holder(hw.QDialog):
        pass

    host = Holder()
    window = Window()
    host.window_settings, host.save_window_settings = window.window_settings, window.save_window_settings
    guide = hw.UserGuide(host)
    guide.show()
    app.processEvents()
    first = (guide.windowTitle(), guide.contents.item(0).text())
    guide.open("plans")
    guide.languages.setCurrentIndex(guide.languages.findData("sw"))
    app.processEvents()
    text = guide.view.toPlainText()
    results.append(check("the guide switches to Kiswahili at the same page", first == ("RadiQ Player User Guide", "Getting started")
                         and guide.windowTitle() == "Mwongozo wa RadiQ Player" and guide.contents.item(0).text() == "Kuanza"
                         and "Kurekodi viunganishi mapema" in text, (first, guide.windowTitle(), text[:60])))
    results.append(check("...and remembers it", window.saved == ["sw"], window.saved))
    guide.search.setText("kengele ukimya")
    shown = [guide.contents.item(r).data(hw.Qt.ItemDataRole.UserRole) for r in range(guide.contents.count()) if not guide.contents.item(r).isHidden()]
    results.append(check("searching in Kiswahili finds the page", "silence" in shown and len(shown) < len(sw), shown))
    guide.search.setText("")
    guide.link(hw.QUrl("page:events"))
    results.append(check("a link opens its page", "Matukio ya muda" in guide.view.toPlainText()))
    host.window_settings = {"guide_language": "sw"}
    again = hw.UserGuide(host)
    results.append(check("the next time it opens in Kiswahili", again.windowTitle() == "Mwongozo wa RadiQ Player" and again.languages.currentData() == "sw"))
    passed = sum(1 for r in results if r)
    print(f"\n{passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
