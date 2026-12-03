"""Build reports/Collins_Masimba_Portfolio.pdf: the whole portfolio in one PDF.

Everything is read from index.html (profile, experience, publications, project
cards, skills), so the PDF always matches the site. Each project also gets its
key results from data/project-reports.json and up to four result figures from
its README. Called by build-project-reports.py; see that file for usage.
"""
import html
import os
import pathlib
import re
import urllib.parse
from html.parser import HTMLParser

PORTFOLIO_PDF = "Collins_Masimba_Portfolio.pdf"
MAX_FIGURES = 4
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


# ---------------------------------------------------------------- tiny DOM

class Node:
    def __init__(self, tag, attrs, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs), parent, []

    @property
    def cls(self):
        return (self.attrs.get("class") or "").split()

    def has(self, *classes):
        return all(c in self.cls for c in classes)

    def walk(self):
        for c in self.children:
            if isinstance(c, Node):
                yield c
                yield from c.walk()

    def find_all(self, pred):
        return [n for n in self.walk() if pred(n)]

    def find(self, pred):
        return next((n for n in self.walk() if pred(n)), None)

    def text(self):
        out = []
        for c in self.children:
            if isinstance(c, str):
                out.append(c)
            elif c.tag == "br":
                out.append(" ")
            elif c.tag not in ("svg", "script", "style"):
                out.append(c.text())
        return re.sub(r"\s+", " ", "".join(out)).strip()

    def inner(self):
        """Inner HTML with classes, icons and inline styles removed (links and <code> kept)."""
        out = []
        for c in self.children:
            if isinstance(c, str):
                out.append(html.escape(c, quote=False))
            elif c.tag in ("svg", "script", "style", "img"):
                continue
            elif c.tag == "a" and c.attrs.get("href", "").startswith("http"):
                out.append(f'<a href="{html.escape(c.attrs["href"])}">{c.inner()}</a>')
            elif c.tag in ("code", "strong", "em", "b", "i"):
                out.append(f"<{c.tag}>{c.inner()}</{c.tag}>")
            else:
                out.append(c.inner())
        return re.sub(r"\s+", " ", "".join(out)).strip()


class Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = Node("root", {})

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(page):
    b = Builder()
    b.feed(page)
    return b.root


# ---------------------------------------------------------------- reading the site

def local_image(root, img):
    """File URI of a card/section image, following its onerror fallback when the first file is missing."""
    if img is None:
        return ""
    candidates = [img.attrs.get("src", "")]
    m = re.search(r"this\.src='([^']+)'", img.attrs.get("onerror", ""))
    if m:
        candidates.append(m.group(1))
    for src in candidates:
        if src.startswith("http"):
            return src
        path = os.path.join(root, src.replace("/", os.sep))
        if src and os.path.exists(path):
            return pathlib.Path(os.path.abspath(path)).as_uri()
    return ""


def read_site(root):
    page = open(os.path.join(root, "index.html"), encoding="utf-8").read()
    dom = parse(page)
    section = lambda i: dom.find(lambda n: n.attrs.get("id") == i)
    site = {}

    top = section("top")
    site["name"] = top.find(lambda n: n.tag == "h1").text()
    paras = top.find_all(lambda n: n.tag == "p")
    site["kicker"] = paras[0].text()
    site["intro"] = paras[1].inner()
    site["photo"] = local_image(root, top.find(lambda n: n.tag == "img" and "Portrait" in n.attrs.get("alt", "")))
    site["hero_image"] = local_image(root, top.find(lambda n: n.tag == "img"))
    site["links"] = [(a.text(), a.attrs["href"]) for a in top.find_all(
        lambda n: n.tag == "a" and n.attrs.get("href", "").startswith(("http", "mailto")))]
    site["stats"] = [(d.find(lambda n: n.tag == "dd").text(), d.find(lambda n: n.tag == "dt").text())
                     for d in top.find_all(lambda n: n.tag == "div" and n.find(lambda x: x.tag == "dd"))
                     if n_children_tags(d) == {"dd", "dt"}]
    footer = dom.find(lambda n: n.tag == "footer")
    site["footer_line"] = " · ".join(s.text() for s in footer.find_all(lambda n: n.tag == "span" and n.parent.tag == "div") if s.text())

    about = section("about")
    site["about"] = [p.inner() for p in about.find_all(lambda n: n.tag == "p" and len(n.text()) > 180 and not n.text().startswith("Thesis"))]
    edu_h = about.find(lambda n: n.tag == "h3" and "B.Sc" in n.text())
    site["education"] = edu_h.text() if edu_h else ""
    site["education_where"] = edu_h.parent.find_all(lambda n: n.tag == "p")[-1].text() if edu_h else ""
    thesis = about.find(lambda n: n.tag == "p" and n.text().startswith("Thesis"))
    site["thesis"] = re.sub(r"^Thesis:\s*", "Thesis: ", thesis.text()) if thesis else ""
    site["news"] = [[p.text() for p in li.find_all(lambda n: n.tag == "p")] for li in
                    (about.find(lambda n: n.tag == "ol") or Node("ol", {})).find_all(lambda n: n.tag == "li")]
    site["interests"] = [(h.text(), h.parent.find(lambda n: n.tag == "p").text())
                         for h in about.find_all(lambda n: n.tag == "h4")]

    pubs = section("publications")
    site["publications"] = []
    for li in pubs.find(lambda n: n.tag == "ol").children:
        if not isinstance(li, Node) or li.tag != "li":
            continue
        ps = [p for p in li.find_all(lambda n: n.tag == "p")]
        site["publications"].append({
            "title": li.find(lambda n: n.tag == "h3").text(),
            "authors": ps[0].inner() if ps else "",
            "venue": " · ".join(p.text() for p in ps[1:-1]),
            "summary": ps[-1].text() if len(ps) > 1 else "",
            "image": local_image(root, li.find(lambda n: n.tag == "img")),
            "links": [(a.text(), a.attrs["href"]) for a in li.find_all(lambda n: n.tag == "a" and n.attrs.get("href", "").startswith("http"))],
        })

    exp = section("experience")
    site["experience"] = []
    for li in exp.find(lambda n: n.tag == "ol").children:
        if not isinstance(li, Node) or li.tag != "li":
            continue
        card = li.find(lambda n: n.tag == "div" and n.has("rounded-2xl"))
        if card is None:
            continue
        role = {"title": card.find(lambda n: n.tag == "h3").text(),
                "dates": (card.find(lambda n: n.tag == "span" and n.has("font-mono")) or Node("span", {})).text(),
                "org": (card.find(lambda n: n.tag == "p" and n.has("font-semibold")) or Node("p", {})).text(),
                "logo": local_image(root, li.find(lambda n: n.tag == "img")),
                "blocks": []}
        for n in card.children:
            if not isinstance(n, Node):
                continue
            if n.tag == "p" and n.has("label-caps"):
                role["blocks"].append(("h", n.text()))
            elif n.tag == "ul":
                role["blocks"].append(("ul", [x.inner() for x in n.find_all(lambda x: x.tag == "li")]))
            elif n.tag == "p" and not n.has("font-semibold"):
                role["blocks"].append(("p", n.inner()))
        site["experience"].append(role)

    proj = section("projects")
    first = proj.find(lambda n: n.tag == "h2")
    site["project_groups"] = [{"title": first.text() if first else "Projects", "subtitle": "", "cards": []}]
    stop = proj.find(lambda n: n.attrs.get("id") == "latest-repos")
    for n in proj.walk():
        if n is stop:
            break
        if n.tag == "h3" and n.has("font-display"):
            sub = None
            nxt = [c for c in n.parent.children if isinstance(c, Node)]
            i = nxt.index(n)
            if i + 1 < len(nxt) and nxt[i + 1].tag == "p":
                sub = nxt[i + 1].text()
            site["project_groups"].append({"title": n.text(), "subtitle": sub or "", "cards": []})
        elif n.tag == "a" and n.has("group") and "github.com/" in n.attrs.get("href", ""):
            title = n.find(lambda x: x.tag in ("h3", "h4"))
            summary = n.find(lambda x: x.tag == "p" and x.has("text-sm"))
            site["project_groups"][-1]["cards"].append({
                "repo": n.attrs["href"].rstrip("/").split("/")[-1],
                "url": n.attrs["href"],
                "title": title.text() if title else "",
                "summary": summary.text() if summary else "",
                "code": (n.find(lambda x: x.tag == "span" and x.has("font-mono")) or Node("span", {})).text(),
                "badge": (n.find(lambda x: x.tag == "span" and x.has("font-semibold")) or Node("span", {})).text(),
                "tags": [t.text() for t in n.find_all(lambda x: x.tag == "span" and x.has("rounded-full") and x.has("border"))],
                "cover": local_image(root, n.find(lambda x: x.tag == "img")),
            })
    # Headings with no cards under them (such as the section title) are dropped.
    site["project_groups"] = [g for g in site["project_groups"] if g["cards"]]

    skills = section("skills")
    site["skills"] = []
    for h in skills.find_all(lambda n: n.tag == "h3"):
        # A list straight after the heading (Languages, Activities) ...
        sibs = [c for c in h.parent.children if isinstance(c, Node)]
        nxt = sibs[sibs.index(h) + 1] if sibs.index(h) + 1 < len(sibs) else None
        if nxt is not None and nxt.tag == "ul":
            items = [" — ".join(s.text() for s in li.find_all(lambda n: n.tag == "span" and n.text())) or li.text()
                     for li in nxt.find_all(lambda n: n.tag == "li")]
            site["skills"].append((h.text(), items))
            continue
        # ... or a card of chips around it (the skill groups).
        box = h.parent
        while box is not None and not box.find(lambda n: n.tag == "span" and n.has("rounded-full")):
            box = box.parent
        chips = [s.text() for s in box.find_all(lambda n: n.tag == "span" and n.has("rounded-full"))] if box else []
        site["skills"].append((h.text(), chips))
    return site


def n_children_tags(node):
    return {c.tag for c in node.children if isinstance(c, Node)}


# ---------------------------------------------------------------- README figures

# Animated GIFs (demo clips) print as one frame and stall the headless browser, so they are left out.
BADGE = re.compile(r"shields\.io|badgen\.net|badge|/workflows/|codecov|travis-ci|\.svg(\?|$)|\.gif(\?|$)|logo|icon", re.I)
RESULTY = re.compile(r"result|plot|figure|fig|sim|test|chart|step|error|graph|response|track|benchmark|demo|output|measure|bench|photo|board|pcb|render|3d", re.I)


def readme_figures(readme, repo, branch, user):
    """Up to MAX_FIGURES (url, caption) pairs, preferring images that look like results."""
    raw = f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/"
    refs = []
    pat = re.compile(r"!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)|<img[^>]*?src=[\"']([^\"']+)[\"'][^>]*>", re.I)
    for m in pat.finditer(readme):
        if m.group(2):
            alt, src = m.group(1), m.group(2)
        else:
            src = m.group(3)
            a = re.search(r"alt=[\"']([^\"']*)[\"']", m.group(0), re.I)
            alt = a.group(1) if a else ""
        if BADGE.search(src):
            continue
        gh = re.match(r"https?://github\.com/([^/]+)/([^/]+)/(?:blob|raw)/(.+)$", src)
        url = f"https://raw.githubusercontent.com/{gh[1]}/{gh[2]}/{gh[3]}" if gh else urllib.parse.urljoin(raw, html.unescape(src))
        if not url.startswith("https://") or any(u == url for u, _ in refs):
            continue
        caption = alt.strip() or os.path.splitext(os.path.basename(urllib.parse.unquote(url)))[0].replace("_", " ").replace("-", " ")
        refs.append((url, caption))
    ranked = sorted(range(len(refs)), key=lambda i: (not RESULTY.search(refs[i][0] + " " + refs[i][1]), i))[:MAX_FIGURES]
    return [refs[i] for i in sorted(ranked)]


NOT_A_FIGURE = re.compile(r"mesh|texture|diffuse|normal_map|logo|icon|favicon|badge|node_modules|third_party|vendor|/\.", re.I)


def repo_figures(paths, repo, branch, user, have):
    """Result images stored in the repo but not shown in its README, to top up `have`."""
    raw = f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/"
    seen = {u for u, _ in have}
    picks = [p for p in paths if re.search(r"\.(png|jpe?g|webp)$", p, re.I) and not NOT_A_FIGURE.search(p)]
    picks.sort(key=lambda p: (not RESULTY.search(p), p.count("/"), p))
    out = list(have)
    for p in picks:
        url = raw + urllib.parse.quote(p)
        if len(out) >= MAX_FIGURES:
            break
        if url not in seen:
            out.append((url, os.path.splitext(os.path.basename(p))[0].replace("_", " ").replace("-", " ")))
    return out


# ---------------------------------------------------------------- the document

CSS = """
@page { size: A4; margin: 15mm 14mm 16mm; }
@page :first { margin: 0; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Segoe UI", system-ui, -apple-system, Arial, sans-serif; color: #1c2333; font-size: 9.8pt; line-height: 1.5; margin: 0; }
a { color: #24407a; text-decoration: none; }
h1, h2, h3, h4 { margin: 0; font-weight: 500; }
.serif { font-family: Georgia, "Times New Roman", serif; }
.cover { height: 297mm; position: relative; color: #fff; background: #0f1c3a; overflow: hidden; break-after: page; }
.cover .bg { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: .28; }
.cover .shade { position: absolute; inset: 0; background: linear-gradient(180deg, rgba(15,28,58,.55), #0f1c3a 78%); }
.cover .in { position: relative; padding: 30mm 20mm 0; }
.cover .kick { font-size: 8.5pt; letter-spacing: .18em; text-transform: uppercase; color: #f0b552; }
.cover h1 { font-family: Georgia, serif; font-size: 44pt; line-height: 1.05; margin: 6mm 0 5mm; }
.cover .intro { font-size: 12.5pt; color: #d6dcea; max-width: 108mm; }
.cover h1, .cover .kick { max-width: 115mm; }
.cover .photo { position: absolute; right: 20mm; top: 30mm; width: 52mm; height: 65mm; object-fit: cover; border-radius: 6mm; border: 1.2mm solid rgba(255,255,255,.18); }
.cover .links { margin-top: 9mm; font-size: 9.5pt; }
.cover .links a { display: inline-block; color: #fff; border: 1px solid rgba(255,255,255,.35); border-radius: 99px; padding: 1.2mm 4mm; margin: 0 2mm 2mm 0; }
.cover .stats { position: absolute; left: 20mm; right: 20mm; bottom: 34mm; display: grid; grid-template-columns: repeat(4, 1fr); gap: 5mm; }
.cover .stats div { border-top: 2px solid #e8a33d; padding-top: 3mm; }
.cover .stats b { display: block; font-family: Georgia, serif; font-size: 22pt; font-weight: 500; color: #f0b552; }
.cover .stats span { font-size: 8.5pt; color: #c9d1e4; }
.cover .foot { position: absolute; left: 20mm; right: 20mm; bottom: 14mm; font-size: 8.5pt; color: #9aa6c2; border-top: 1px solid rgba(255,255,255,.15); padding-top: 3mm; }
.toc { margin-top: 12mm; font-size: 10pt; color: #d6dcea; columns: 2; }
.toc b { color: #f0b552; font-weight: 600; margin-right: 2mm; }
section.part { break-before: page; }
.part-head { border-bottom: 2px solid #e8a33d; padding-bottom: 2mm; margin-bottom: 5mm; }
.part-head .num { font-size: 8pt; letter-spacing: .18em; text-transform: uppercase; color: #8a6420; }
.part-head h2 { font-family: Georgia, serif; font-size: 22pt; }
.lead p { font-size: 10.5pt; margin: 0 0 3mm; }
.two { display: grid; grid-template-columns: 1.25fr 1fr; gap: 7mm; margin-top: 4mm; }
.box { border: 1px solid #d8dde8; border-radius: 3mm; padding: 4mm 5mm; background: #fbfaf7; break-inside: avoid; }
.box h3 { font-size: 11pt; font-weight: 600; margin-bottom: 1.5mm; }
.label { font-size: 7.5pt; letter-spacing: .16em; text-transform: uppercase; color: #8a6420; font-weight: 600; margin: 0 0 1.5mm; }
.news { list-style: none; margin: 0; padding: 0; }
.news li { display: grid; grid-template-columns: 17mm 1fr; gap: 2mm; margin-bottom: 1.6mm; font-size: 9pt; }
.news li b { color: #8a6420; font-weight: 600; }
.interests { display: grid; grid-template-columns: 1fr 1fr; gap: 4mm; margin-top: 5mm; }
.interests div { border-left: 3px solid #e8a33d; padding-left: 3.5mm; break-inside: avoid; }
.interests h4 { font-size: 10pt; font-weight: 600; }
.interests p { margin: 1mm 0 0; font-size: 9pt; color: #4a5266; }
.role { break-inside: avoid-page; margin-bottom: 6mm; border: 1px solid #d8dde8; border-left: 4px solid #c46a3c; border-radius: 3mm; padding: 4mm 5mm; }
.role-top { display: grid; grid-template-columns: 11mm 1fr auto; gap: 3mm; align-items: start; }
.role-top img { width: 11mm; height: 11mm; object-fit: contain; border-radius: 2mm; border: 1px solid #e1e5ee; }
.role h3 { font-size: 12pt; font-weight: 600; }
.role .org { color: #a4532c; font-weight: 600; font-size: 9.5pt; }
.role .dates { font-family: Consolas, monospace; font-size: 8pt; background: #0f1c3a; color: #fff; border-radius: 99px; padding: .6mm 2.6mm; white-space: nowrap; }
.role .group { font-size: 7.5pt; letter-spacing: .14em; text-transform: uppercase; color: #a4532c; font-weight: 600; margin: 3.2mm 0 1mm; break-after: avoid; }
.role ul { margin: 0; padding-left: 4.5mm; }
.role li { margin: .8mm 0; break-inside: avoid; }
.role p.note { font-size: 8.5pt; color: #5b6475; margin: 1.5mm 0 0; }
code { font-family: Consolas, monospace; font-size: 8.5pt; background: #f1f3f6; padding: 0 1mm; border-radius: 1mm; }
.pub { display: grid; grid-template-columns: 52mm 1fr; gap: 5mm; margin-bottom: 6mm; break-inside: avoid; }
.pub img { width: 52mm; height: 32mm; object-fit: cover; border-radius: 2mm; }
.pub h3 { font-family: Georgia, serif; font-size: 12pt; }
.pub p { margin: 1mm 0; font-size: 9pt; }
.pub .venue { color: #8a6420; font-style: italic; }
.group-head { margin: 2mm 0 4mm; break-after: avoid; }
.group-head h3 { font-family: Georgia, serif; font-size: 16pt; }
.group-head p { margin: 1mm 0 0; color: #5b6475; font-size: 9pt; }
.group-head + .project { break-before: avoid; }
.project { border: 1px solid #d8dde8; border-radius: 3mm; overflow: hidden; margin-bottom: 6mm; break-inside: avoid-page; }
.p-head { display: grid; grid-template-columns: 1fr 50mm; background: #0f1c3a; color: #fff; }
.p-head .t { padding: 4.5mm 5mm; border-top: 4px solid #e8a33d; }
.p-head .code { font-family: Consolas, monospace; font-size: 8pt; color: #f0b552; }
.p-head .badge { font-size: 7.5pt; border: 1px solid rgba(255,255,255,.35); border-radius: 99px; padding: .3mm 2.2mm; margin-left: 2mm; }
.p-head h4 { font-family: Georgia, serif; font-size: 14pt; margin: 1.5mm 0 1.5mm; }
.p-head p { margin: 0; font-size: 8.8pt; color: #c9d1e4; }
.p-head .ph { position: relative; min-height: 36mm; }
.p-head .ph img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block; }
.p-body { padding: 3.5mm 5mm 4mm; }
.tags span { display: inline-block; font-size: 7.5pt; border: 1px solid #c9d3e6; color: #24407a; background: #eef2fa; border-radius: 99px; padding: 0 2.4mm; margin: 0 1.2mm 1.2mm 0; }
.status { font-size: 8.3pt; color: #5b6475; margin: 1mm 0 2mm; }
.results { border-left: 3px solid #e8a33d; background: #fbfaf7; padding: 2.5mm 4mm; border-radius: 0 2mm 2mm 0; }
.results ul { margin: 0; padding-left: 4.5mm; }
.results li { margin: .7mm 0; font-size: 9pt; }
.figs { display: grid; grid-template-columns: 1fr 1fr; gap: 3mm; margin-top: 3mm; }
.figs figure { margin: 0; border: 1px solid #e1e5ee; border-radius: 2mm; padding: 1.5mm; background: #fff; break-inside: avoid; }
.figs img { width: 100%; height: 46mm; object-fit: contain; display: block; }
.figs figcaption { font-size: 7.5pt; color: #5b6475; margin-top: 1mm; text-align: center; }
.p-links { font-size: 8pt; margin-top: 2.5mm; color: #5b6475; }
.skills { display: grid; grid-template-columns: 1fr 1fr; gap: 5mm; }
.skills .box span.chip { display: inline-block; font-size: 8.5pt; border: 1px solid #c9d3e6; background: #eef2fa; color: #24407a; border-radius: 99px; padding: .2mm 2.6mm; margin: 0 1.4mm 1.6mm 0; }
.end { margin-top: 10mm; padding-top: 3mm; border-top: 1px solid #e1e5ee; font-size: 8.5pt; color: #6b7385; }
"""


def build_portfolio_html(site, notes_all, figures, site_url, today):
    e = html.escape
    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(site["name"])} — Portfolio</title><style>{CSS}</style></head><body>']

    parts = ["About", "Experience", "Publications", "Projects", "Skills"]
    links = "".join(f'<a href="{e(h)}">{e(t)}</a>' for t, h in site["links"] if t)
    stats = "".join(f"<div><b>{e(v)}</b><span>{e(k)}</span></div>" for v, k in site["stats"])
    out.append(f'''<section class="cover">
  {f'<img class="bg" src="{site["hero_image"]}" alt="">' if site["hero_image"] else ''}<div class="shade"></div>
  <div class="in">
    <p class="kick">{e(site["kicker"])}</p>
    <h1>{e(site["name"])}</h1>
    <p class="intro">{site["intro"]}</p>
    <div class="links">{links}<a href="{e(site_url)}">{e(site_url)}</a></div>
    <div class="toc">{"".join(f"<div><b>{i:02d}</b>{p}</div>" for i, p in enumerate(parts, 1))}</div>
  </div>
  {f'<img class="photo" src="{site["photo"]}" alt="">' if site["photo"] else ''}
  <div class="stats">{stats}</div>
  <div class="foot">Portfolio · generated {e(today)} from {e(site_url)} · {e(site["footer_line"])}</div>
</section>''')

    # About
    news = "".join(f"<li><b>{e(n[0])}</b><span>{e(n[1])}</span></li>" for n in site["news"] if len(n) >= 2)
    interests = "".join(f"<div><h4>{e(t)}</h4><p>{e(p)}</p></div>" for t, p in site["interests"])
    out.append(f'''<section class="part"><div class="part-head"><div class="num">01 · About</div><h2>Research profile</h2></div>
<div class="lead">{"".join(f"<p>{p}</p>" for p in site["about"])}</div>
<div class="two">
  <div class="box"><p class="label">Education</p><h3>{e(site["education"])}</h3><p>{e(site["education_where"])}</p><p style="font-size:9pt;color:#4a5266">{e(site["thesis"])}</p></div>
  <div class="box"><p class="label">Latest news</p><ul class="news">{news}</ul></div>
</div>
<p class="label" style="margin-top:6mm">Research interests</p><div class="interests">{interests}</div></section>''')

    # Experience
    roles = []
    for r in site["experience"]:
        body = []
        for kind, val in r["blocks"]:
            if kind == "h":
                body.append(f'<p class="group">{e(val)}</p>')
            elif kind == "ul":
                body.append("<ul>" + "".join(f"<li>{x}</li>" for x in val) + "</ul>")
            elif val:
                body.append(f'<p class="note">{val}</p>')
        logo = f'<img src="{r["logo"]}" alt="">' if r["logo"] else "<span></span>"
        roles.append(f'''<div class="role"><div class="role-top">{logo}<div><h3>{e(r["title"])}</h3><div class="org">{e(r["org"])}</div></div><span class="dates">{e(r["dates"])}</span></div>{"".join(body)}</div>''')
    out.append(f'<section class="part"><div class="part-head"><div class="num">02 · Experience</div><h2>Experience</h2></div>{"".join(roles)}</section>')

    # Publications
    pubs = []
    for p in site["publications"]:
        plinks = " · ".join(f'<a href="{e(h)}">{e(t)}</a>' for t, h in p["links"])
        img = f'<img src="{p["image"]}" alt="">' if p["image"] else "<span></span>"
        pubs.append(f'<div class="pub">{img}<div><h3>{e(p["title"])}</h3><p>{p["authors"]}</p><p class="venue">{e(p["venue"])}</p><p>{e(p["summary"])}</p><p>{plinks}</p></div></div>')
    out.append(f'<section class="part"><div class="part-head"><div class="num">03 · Publications</div><h2>Peer-reviewed papers</h2></div>{"".join(pubs)}</section>')

    # Projects
    blocks = []
    for g in site["project_groups"]:
        sub = f"<p>{e(g['subtitle'])}</p>" if g["subtitle"] else ""
        blocks.append(f'<div class="group-head"><h3>{e(g["title"])}</h3>{sub}</div>')
        for c in g["cards"]:
            notes = notes_all.get(c["repo"], {})
            res = notes.get("results", [])
            figs = figures.get(c["repo"], [])
            fig_html = "".join(f'<figure><img src="{e(u)}" alt=""><figcaption>{e(cap)}</figcaption></figure>' for u, cap in figs)
            badge = f'<span class="badge">{e(c["badge"])}</span>' if c["badge"] else ""
            cover = f'<div class="ph"><img src="{e(c["cover"])}" alt=""></div>' if c["cover"] else ""
            blocks.append(f'''<div class="project">
  <div class="p-head" style="{'' if cover else 'grid-template-columns:1fr'}"><div class="t"><span class="code">{e(c["code"])}</span>{badge}<h4>{e(c["title"])}</h4><p>{e(c["summary"])}</p></div>{cover}</div>
  <div class="p-body">
    <div class="tags">{"".join(f"<span>{e(t)}</span>" for t in c["tags"])}</div>
    {f'<p class="status"><strong>Status:</strong> {e(notes["status"])}</p>' if notes.get("status") else ""}
    {('<div class="results"><p class="label">Key results</p><ul>' + "".join(f"<li>{e(x)}</li>" for x in res) + "</ul></div>") if res else ""}
    {f'<div class="figs">{fig_html}</div>' if fig_html else ""}
    <p class="p-links">Code: <a href="{e(c["url"])}">{e(c["url"])}</a> · Full report: <a href="{e(site_url)}reports/{e(c["repo"])}.pdf">{e(site_url)}reports/{e(c["repo"])}.pdf</a></p>
  </div>
</div>''')
    count = sum(len(g["cards"]) for g in site["project_groups"])
    out.append(f'<section class="part"><div class="part-head"><div class="num">04 · Projects</div><h2>Projects ({count})</h2></div>{"".join(blocks)}</section>')

    # Skills
    sk = []
    for title, items in site["skills"]:
        if items:
            sk.append(f'<div class="box"><h3>{e(title)}</h3><div>{"".join(f"<span class=chip>{e(i)}</span>" for i in items)}</div></div>')
    out.append(f'<section class="part"><div class="part-head"><div class="num">05 · Skills</div><h2>Methods &amp; tools</h2></div><div class="skills">{"".join(sk)}</div>'
               f'<p class="end">{e(site["name"])} · {e(site_url)} · {e(site["footer_line"])}</p></section>')
    out.append("</body></html>")
    return "\n".join(out)
