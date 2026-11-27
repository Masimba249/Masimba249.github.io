// Regenerates data/repos.json with the newest public repositories, for the
// "Latest on GitHub" section of index.html. Run by
// .github/workflows/update-videos.yml (daily, on push, or by hand) so visitors'
// browsers never call the GitHub API themselves.
//
// Left out: forks, archived repos, this site's own repo, the profile README
// repo, repos already featured as project cards in index.html, and any repo
// tagged with the topic "hide-portfolio".
import fs from 'node:fs';

const GITHUB_USER = 'Masimba249';
const MAX_REPOS = 6;
const HIDE_TOPIC = 'hide-portfolio';
const TOKEN = process.env.GITHUB_TOKEN;
const API_HEADERS = {
  Accept: 'application/vnd.github+json',
  ...(TOKEN ? { Authorization: `Bearer ${TOKEN}` } : {})
};

// Repos already shown as cards in the Projects section, so they are not listed twice.
function featuredRepos(html) {
  const start = html.indexOf('id="projects"');
  const end = html.indexOf('id="latest-repos"');
  const section = start >= 0 ? html.slice(start, end > start ? end : undefined) : '';
  const re = new RegExp(`href="https://github\\.com/${GITHUB_USER}/([^"/?#]+)"`, 'gi');
  const names = new Set();
  let m;
  while ((m = re.exec(section))) names.add(m[1].toLowerCase());
  return names;
}

async function fetchAllRepos() {
  const repos = [];
  for (let page = 1; page <= 10; page++) {
    const res = await fetch(
      `https://api.github.com/users/${GITHUB_USER}/repos?type=owner&sort=created&direction=desc&per_page=100&page=${page}`,
      { headers: API_HEADERS }
    );
    if (!res.ok) throw new Error(`GitHub API returned ${res.status}`);
    const batch = await res.json();
    repos.push(...batch);
    if (batch.length < 100) break;
  }
  return repos;
}

// Badges and icons are not cover material.
const NOT_A_COVER = /shields\.io|badgen\.net|badge|\/workflows\/|codecov|travis-ci|\.svg(\?|$)/i;

// The first real image in the repo's README, as an absolute URL, or null.
// Relative paths and github.com/.../blob/... links become raw.githubusercontent.com URLs.
async function readmeCover(repo) {
  const res = await fetch(`https://api.github.com/repos/${GITHUB_USER}/${repo.name}/readme`, {
    headers: { ...API_HEADERS, Accept: 'application/vnd.github.v3.raw' }
  });
  if (!res.ok) return null;
  const readme = await res.text();
  const rawBase = `https://raw.githubusercontent.com/${GITHUB_USER}/${repo.name}/${repo.default_branch || 'main'}/`;
  const refs = [];
  const re = /!\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)|<img[^>]+src=["']([^"']+)["']/gi;
  let m;
  while ((m = re.exec(readme))) refs.push(m[1] || m[2]);
  for (const ref of refs) {
    if (NOT_A_COVER.test(ref)) continue;
    const blob = ref.match(/^https?:\/\/github\.com\/([^/]+)\/([^/]+)\/(?:blob|raw)\/(.+)$/i);
    const candidate = blob ? `https://raw.githubusercontent.com/${blob[1]}/${blob[2]}/${blob[3]}` : ref;
    try {
      const url = new URL(candidate, rawBase);
      if (url.protocol === 'https:') return url.href;
    } catch {
      // not a usable URL; try the next image
    }
  }
  return null;
}

async function main() {
  const html = fs.readFileSync('index.html', 'utf8');
  const featured = featuredRepos(html);
  const skip = new Set([`${GITHUB_USER}.github.io`, GITHUB_USER].map((n) => n.toLowerCase()));

  const latest = (await fetchAllRepos())
    .filter((r) => !r.fork && !r.archived && !r.private)
    .filter((r) => !skip.has(r.name.toLowerCase()) && !featured.has(r.name.toLowerCase()))
    .filter((r) => !(r.topics || []).includes(HIDE_TOPIC))
    .sort((a, b) => new Date(b.created_at) - new Date(a.created_at))
    .slice(0, MAX_REPOS);

  const repos = [];
  for (const r of latest) {
    let image = null;
    try {
      image = await readmeCover(r);
    } catch (e) {
      console.error(`${r.name}: ${e.message}`);
    }
    repos.push({
      name: r.name,
      url: r.html_url,
      description: r.description || '',
      language: r.language || '',
      topics: (r.topics || []).slice(0, 3),
      stars: r.stargazers_count,
      created_at: r.created_at,
      pushed_at: r.pushed_at,
      // README image if there is one; the page falls back to GitHub's preview card.
      image,
      preview_image: `https://opengraph.githubassets.com/1/${GITHUB_USER}/${r.name}`
    });
  }

  fs.mkdirSync('data', { recursive: true });
  // No timestamp in the file, so the workflow only commits when the list really changes.
  fs.writeFileSync('data/repos.json', JSON.stringify({ repos }, null, 2) + '\n');
  console.log(`Wrote data/repos.json with ${repos.length} repositories.`);
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
