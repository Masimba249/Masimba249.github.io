"""Build a downloadable PDF report for every project card in index.html.

Each report has a cover section (title, summary and tags from the card, key
results from data/project-reports.json) followed by the project's README,
rendered by GitHub's Markdown API so tables and code look as they do on GitHub.
The HTML is printed to PDF with a headless Chromium browser (Edge or Chrome).

Usage (from the site folder):
    python scripts/build-project-reports.py            # all projects
    python scripts/build-project-reports.py Repo-Name  # just one
    python scripts/build-project-reports.py --changed  # only what changed
    python scripts/build-project-reports.py --portfolio-only  # just the full portfolio PDF

Output: reports/<Repo-Name>.pdf, plus reports/manifest.json, which records what
each PDF was built from: the project repo's latest commit, the card text, the
key results and this script. --changed rebuilds only the PDFs whose inputs
differ, which is how the GitHub workflow keeps every PDF current.

It also builds reports/Collins_Masimba_Portfolio.pdf, the whole portfolio in one
file (see scripts/portfolio_pdf.py), whenever the page, the key results, any
project repo or these scripts change.
Set GITHUB_TOKEN to avoid the 60-requests-per-hour limit on the Markdown API.
"""
import datetime
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

USER = "Masimba249"
SITE = "https://masimba249.github.io/"
AUTHOR = "Collins Masimba"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "reports")
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium-browser",
    "/usr/bin/chromium",
]
BADGE = re.compile(r"shields\.io|badgen\.net|/badge|/workflows/|codecov|travis-ci", re.I)


def http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "portfolio-report-builder", **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read().decode("utf-8", "replace")


def projects_from_index():
    """(repo, title, summary) for every project card on the page."""
    page = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
    cards = re.findall(
        r'<a href="https://github\.com/' + USER + r'/([^"]+)" target="_blank" rel="noreferrer" class="(?:reveal )?group[^"]*">(.*?)</a>',
        page, re.S)
    out = []
    for repo, body in cards:
        title = re.search(r"<h[34][^>]*>(.*?)</h[34]>", body, re.S)
        summary = re.search(r"<p class=\"mt-[0-9.]+ text-sm[^\"]*\">(.*?)</p>", body, re.S)
        tags = re.findall(r"<span class=\"rounded-full border[^\"]*\">([^<]+)</span>", body)
        out.append({
            "repo": repo,
            "title": html.unescape(re.sub(r"<[^>]+>", "", title.group(1))).strip() if title else repo,
            "summary": html.unescape(re.sub(r"<[^>]+>", "", summary.group(1))).strip() if summary else "",
            "tags": [html.unescape(t) for t in tags],
        })
    return out


def head_commit(repo):
    """Latest commit on the repo's default branch, or "" if it can't be read."""
    try:
        out = subprocess.run(["git", "ls-remote", f"https://github.com/{USER}/{repo}", "HEAD"],
                             capture_output=True, text=True, timeout=60).stdout
        return out.split()[0] if out.strip() else ""
    except Exception:
        return ""


def repo_files(repo, branch):
    """Every file path in the repo, from the GitHub API ([] if it can't be read)."""
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    try:
        tree = json.loads(http(f"https://api.github.com/repos/{USER}/{repo}/git/trees/{branch}?recursive=1", headers=headers))
        return [t["path"] for t in tree.get("tree", []) if t.get("type") == "blob"]
    except Exception:
        return []


def fingerprint(project, notes, commit):
    script = open(os.path.abspath(__file__), "rb").read()
    data = json.dumps([project, notes, commit, hashlib.sha256(script).hexdigest()], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def fetch_readme(repo):
    for branch in ("main", "master"):
        for name in ("README.md", "readme.md", "Readme.md"):
            try:
                return branch, http(f"https://raw.githubusercontent.com/{USER}/{repo}/{branch}/{name}")
            except Exception:
                continue
    return "main", ""


def render_markdown(text, repo):
    headers = {"Accept": "application/vnd.github+json", "Content-Type": "application/json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    # "markdown" mode renders like a README page (soft line breaks); "gfm" would turn every newline into <br>.
    body = json.dumps({"text": text, "mode": "markdown", "context": f"{USER}/{repo}"}).encode()
    return http("https://api.github.com/markdown", data=body, headers=headers)


def fix_urls(body, repo, branch):
    raw = f"https://raw.githubusercontent.com/{USER}/{repo}/{branch}/"
    blob = f"https://github.com/{USER}/{repo}/blob/{branch}/"

    def img(m):
        src = html.unescape(m.group(2))
        if BADGE.search(src):
            return ""
        gh = re.match(r"https?://github\.com/([^/]+)/([^/]+)/(?:blob|raw)/(.+)$", src)
        if gh:
            src = f"https://raw.githubusercontent.com/{gh[1]}/{gh[2]}/{gh[3]}"
        elif not re.match(r"https?:|data:", src):
            src = urllib.parse.urljoin(raw, src)
        return m.group(1) + html.escape(src, quote=True) + m.group(3)

    def link(m):
        href = html.unescape(m.group(2))
        if not re.match(r"https?:|mailto:|#", href):
            href = urllib.parse.urljoin(blob, href)
        return m.group(1) + html.escape(href, quote=True) + m.group(3)

    body = re.sub(r'(<img[^>]*?\ssrc=")([^"]+)(")', img, body)
    body = re.sub(r'(<a[^>]*?\shref=")([^"]+)(")', link, body)
    body = re.sub(r'<a[^>]+class="anchor"[^>]*>.*?</a>', "", body, flags=re.S)  # heading link icons
    body = re.sub(r'\sloading="lazy"', "", body)
    body = re.sub(r"<a[^>]*>\s*</a>", "", body)  # links left empty after badge removal
    body = re.sub(r"<p>\s*</p>", "", body)
    return body


CSS = """
@page { size: A4; margin: 16mm 15mm 18mm; }
* { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Segoe UI", system-ui, -apple-system, Arial, sans-serif; color: #1c2333; font-size: 10.5pt; line-height: 1.55; margin: 0; }
.cover { border-radius: 10px; overflow: hidden; border: 1px solid #d8dde8; margin-bottom: 18px; }
.band { background: #0f1c3a; color: #fff; padding: 22px 24px 18px; border-bottom: 5px solid #e8a33d; }
.kicker { font-size: 8pt; letter-spacing: .16em; text-transform: uppercase; color: #f0b552; margin: 0 0 6px; }
.band h1 { font-family: Georgia, "Times New Roman", serif; font-weight: 500; font-size: 22pt; line-height: 1.2; margin: 0 0 8px; border: 0; }
.meta { font-size: 9pt; color: #c9d1e4; margin: 0; }
.meta a { color: #f0b552; }
.inner { padding: 16px 24px 18px; background: #fbfaf7; }
.summary { font-size: 11pt; margin: 0 0 10px; }
.tags span { display: inline-block; font-size: 8pt; border: 1px solid #c9d3e6; color: #24407a; background: #eef2fa; border-radius: 99px; padding: 1px 9px; margin: 0 4px 4px 0; }
.status { font-size: 8.5pt; color: #5b6475; margin: 8px 0 0; }
.results { margin-top: 12px; border-left: 4px solid #e8a33d; background: #fff; padding: 10px 14px; border-radius: 0 6px 6px 0; }
.results h2 { font-size: 11pt; margin: 0 0 6px; border: 0; padding: 0; }
.results ul { margin: 0; padding-left: 18px; }
.results li { margin: 3px 0; }
.docs-title { font-size: 8pt; letter-spacing: .16em; text-transform: uppercase; color: #8a6420; margin: 22px 0 4px; }
.readme h1 { font-family: Georgia, serif; font-weight: 500; font-size: 17pt; border-bottom: 1px solid #e1e5ee; padding-bottom: 4px; }
.readme h2 { font-size: 13pt; border-bottom: 1px solid #e1e5ee; padding-bottom: 3px; margin-top: 18px; }
.readme h3 { font-size: 11.5pt; margin-top: 14px; }
.readme h1, .readme h2, .readme h3 { break-after: avoid; }
.readme img { max-width: 100%; max-height: 120mm; height: auto; display: block; margin: 8px auto; break-inside: avoid; }
.readme table { border-collapse: collapse; width: 100%; font-size: 9pt; margin: 8px 0; break-inside: avoid; }
.readme th, .readme td { border: 1px solid #d8dde8; padding: 4px 7px; text-align: left; vertical-align: top; }
.readme th { background: #f1f4f9; }
.readme pre { background: #f5f6f8; border: 1px solid #e1e5ee; border-radius: 6px; padding: 8px 10px; font-size: 8pt; white-space: pre-wrap; word-break: break-word; }
.readme code { font-family: Consolas, "Courier New", monospace; font-size: 8.5pt; background: #f1f3f6; padding: 0 3px; border-radius: 3px; }
.readme pre code { background: none; padding: 0; }
.readme blockquote { margin: 8px 0; padding: 4px 12px; border-left: 3px solid #c9d3e6; color: #4a5266; }
.readme a { color: #24407a; word-break: break-word; }
.readme .markdown-alert { border-left: 3px solid #e8a33d; padding: 4px 12px; margin: 8px 0; }
.readme svg { display: none; }
footer { margin-top: 24px; padding-top: 8px; border-top: 1px solid #e1e5ee; font-size: 8pt; color: #6b7385; }
"""


def build_html(project, notes, readme_html):
    esc = html.escape
    repo_url = f"https://github.com/{USER}/{project['repo']}"
    results = notes.get("results", [])
    today = datetime.date.today().strftime("%d %B %Y")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>{esc(project['title'])} — {AUTHOR}</title><style>{CSS}</style></head><body>
<section class="cover">
  <div class="band">
    <p class="kicker">Project report · {AUTHOR}</p>
    <h1>{esc(project['title'])}</h1>
    <p class="meta">Source: <a href="{repo_url}">{repo_url}</a><br>Portfolio: <a href="{SITE}">{SITE}</a> · Generated {today}</p>
  </div>
  <div class="inner">
    <p class="summary">{esc(project['summary'])}</p>
    <div class="tags">{''.join(f'<span>{esc(t)}</span>' for t in project['tags'])}</div>
    {f'<p class="status"><strong>Status:</strong> {esc(notes["status"])}</p>' if notes.get("status") else ''}
    {('<div class="results"><h2>Key results</h2><ul>' + ''.join(f'<li>{esc(r)}</li>' for r in results) + '</ul></div>') if results else ''}
  </div>
</section>
<p class="docs-title">Full project documentation</p>
<article class="readme">{readme_html}</article>
<footer>{AUTHOR} · {SITE} · Full source code, data and figures: {repo_url}</footer>
</body></html>"""


def find_browser():
    for path in BROWSERS:
        if os.path.exists(path):
            return path
    for name in ("msedge", "google-chrome", "chromium", "chrome"):
        if shutil.which(name):
            return shutil.which(name)
    sys.exit("No Edge or Chrome found to print the PDFs.")


def print_pdf(browser, html_path, pdf_path, timeout=180):
    profile = tempfile.mkdtemp(prefix="pdfprofile-")
    extra = [] if os.name == "nt" else ["--no-sandbox"]  # GitHub's Linux runners
    try:
        subprocess.run([
            browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", *extra,
            f"--user-data-dir={profile}", "--no-pdf-header-footer", "--print-to-pdf-no-header",
            "--virtual-time-budget=20000", "--run-all-compositor-stages-before-draw",
            f"--print-to-pdf={pdf_path}", pathlib.Path(html_path).as_uri(),
        ], check=True, capture_output=True, timeout=timeout)
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def main():
    args = sys.argv[1:]
    changed_only = "--changed" in args
    only = {a for a in args if not a.startswith("--")}
    notes_all = json.load(open(os.path.join(ROOT, "data", "project-reports.json"), encoding="utf-8"))
    manifest_path = os.path.join(OUT_DIR, "manifest.json")
    try:
        manifest = json.load(open(manifest_path, encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    def save_manifest():
        with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)
            f.write("\n")

    portfolio_only = "--portfolio-only" in args
    browser = None
    os.makedirs(OUT_DIR, exist_ok=True)
    work = tempfile.mkdtemp(prefix="reports-")
    built = 0
    commits = {}
    for project in projects_from_index():
        repo = project["repo"]
        if only and repo not in only:
            continue
        notes = notes_all.get(repo, {})
        commit = commits[repo] = head_commit(repo)
        if portfolio_only:
            continue
        fp = fingerprint(project, notes, commit)
        pdf_path = os.path.join(OUT_DIR, repo + ".pdf")
        if changed_only and commit and manifest.get(repo) == fp and os.path.exists(pdf_path):
            continue
        browser = browser or find_browser()
        branch, readme = fetch_readme(repo)
        readme = re.sub(r"<!--.*?-->", "", readme, flags=re.S)
        body = fix_urls(render_markdown(readme, repo), repo, branch) if readme.strip() else "<p>No README in the repository yet.</p>"
        page = build_html(project, notes, body)
        html_path = os.path.join(work, repo + ".html")
        open(html_path, "w", encoding="utf-8").write(page)
        print_pdf(browser, html_path, pdf_path)
        print(f"{repo}: {os.path.getsize(pdf_path) // 1024} KB")
        built += 1
        if commit:
            manifest[repo] = fp
            save_manifest()
    print(f"Built {built} project report(s) in reports/.")
    if not only:
        build_portfolio(changed_only, commits, notes_all, manifest, save_manifest, work, browser)
    shutil.rmtree(work, ignore_errors=True)


def build_portfolio(changed_only, commits, notes_all, manifest, save_manifest, work, browser):
    """reports/Collins_Masimba_Portfolio.pdf, rebuilt only when one of its inputs changed."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import portfolio_pdf

    def file_hash(*parts):
        return hashlib.sha256(open(os.path.join(ROOT, *parts), "rb").read()).hexdigest()
    key = "__portfolio__"
    fp = hashlib.sha256(json.dumps([
        file_hash("index.html"), file_hash("data", "project-reports.json"),
        file_hash("scripts", "build-project-reports.py"), file_hash("scripts", "portfolio_pdf.py"),
        sorted(commits.items()),
    ]).encode()).hexdigest()
    pdf_path = os.path.join(OUT_DIR, portfolio_pdf.PORTFOLIO_PDF)
    if changed_only and all(commits.values()) and manifest.get(key) == fp and os.path.exists(pdf_path):
        print("Portfolio PDF is up to date.")
        return
    site = portfolio_pdf.read_site(ROOT)
    figures = {}
    for group in site["project_groups"]:
        for card in group["cards"]:
            branch, readme = fetch_readme(card["repo"])
            readme = re.sub(r"<!--.*?-->", "", readme, flags=re.S)
            figs = portfolio_pdf.readme_figures(readme, card["repo"], branch, USER)
            if len(figs) < 2:
                figs = portfolio_pdf.repo_figures(repo_files(card["repo"], branch), card["repo"], branch, USER, figs)
            figures[card["repo"]] = figs
    page = portfolio_pdf.build_portfolio_html(site, notes_all, figures, SITE, datetime.date.today().strftime("%d %B %Y"))
    html_path = os.path.join(work, "portfolio.html")
    open(html_path, "w", encoding="utf-8").write(page)
    print_pdf(browser or find_browser(), html_path, pdf_path, timeout=420)
    print(f"{portfolio_pdf.PORTFOLIO_PDF}: {os.path.getsize(pdf_path) // 1024} KB")
    if all(commits.values()):
        manifest[key] = fp
        save_manifest()


if __name__ == "__main__":
    main()
