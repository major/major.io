#!/usr/bin/env python3
"""Smoke-check the built site and the homepage's uncompressed resource budget."""
from collections import Counter
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit, unquote
import xml.etree.ElementTree as ET

ROOT = Path('public').resolve()
FONT_URLS = {
    '../fonts/source-serif-4-latin-400-normal.woff2',
    '../fonts/iosevka-latin-400-normal.woff2',
}
FONT_REFERENCE = re.compile(
    r'(?<![\w-])(?i:url)\(\s*([\'"]?)('
    + '|'.join(map(re.escape, sorted(FONT_URLS)))
    + r')\1\s*\)'
)


def stylesheet_fonts(stylesheet):
    """Allow only known CSS-relative fonts and return their built paths."""
    css = re.sub(r'/\*.*?\*/', '', stylesheet.read_text(), flags=re.DOTALL)
    assert '\\' not in css, f'Unexpected CSS escape in {stylesheet.name}'
    references = [match[2] for match in FONT_REFERENCE.finditer(css)]
    remaining = FONT_REFERENCE.sub('', css)
    assert not re.search(r'\burl\s*\(|@import\b', remaining, re.IGNORECASE), (
        f'Unexpected CSS URL or import in {stylesheet.name}'
    )
    if references:
        assert len(references) == len(set(references)) and 'marginalia' in stylesheet.name, (
            f'Unexpected font reference in {stylesheet.name}'
        )
    return {(stylesheet.parent / url).resolve() for url in references}


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.resources = set()
        self.stylesheets = set()
        self.has_srcset = False
        self.links = []
        self.ids = set()
        self.theme_selects = []
        self.frames = []
        self.h1_texts = []
        self.in_h1 = False
        self.starts = []
        self.feed(html)
    def handle_starttag(self, tag, attrs):
        if tag == 'h1':
            self.h1_texts.append('')
            self.in_h1 = True
        a = dict(attrs)
        self.starts.append((tag, a))
        if tag == 'select' and a.get('id') == 'theme-select':
            self.theme_selects.append(a)
        self.has_srcset |= 'srcset' in a
        if tag == 'iframe':
            self.frames.append(a)
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])
        if a.get('id'):
            self.ids.add(a['id'])
        url = None
        if tag == 'link':
            rel = set((a.get('rel') or '').lower().split())
            href = a.get('href')
            if rel & {'stylesheet', 'icon', 'preload'}:
                url = href
            if href and ('stylesheet' in rel or ('preload' in rel and a.get('as') == 'style')):
                self.stylesheets.add(href)
        if tag in {'script', 'img', 'iframe', 'video', 'source'}:
            url = a.get('src')
        if url:
            self.resources.add(url)

    def handle_endtag(self, tag):
        """Stop collecting heading text at the end of each h1."""
        if tag == 'h1':
            self.in_h1 = False

    def handle_data(self, data):
        """Collect text inside the current h1, including inline markup."""
        if self.in_h1:
            self.h1_texts[-1] += data


def check_nested_post_toc():
    """Check the responsive TOCs, nesting, targets, and disclosure placement."""
    html = (ROOT / 'p/poor-charlies-almanac/index.html').read_text()
    page = Page(html)
    assert html.count('On this page') == 2, 'Eligible post needs both TOC views'
    disclosure = re.search(r'<details\b([^>]*)><summary>On this page</summary>(.*?)</details>', html, re.S)
    assert disclosure and not re.search(r'\bopen\b', disclosure[1]), 'TOC disclosure must start closed'
    intro = html.index('I recently finished reading')
    assert re.search(
        r'</h1>\s*<p\b[^>]*>Topics: <a href=["\']?/tags/advice/["\']?>Advice</a>, '
        r'<a href=["\']?/tags/books/["\']?>Books</a>\s*(?:</p>\s*)?</header>',
        html[:intro],
    ), 'Topics must follow the post title with linked tags separated by comma and space'
    assert intro < disclosure.start() and re.match(
        r'\s*<h1\b[^>]*\bid=["\']?what-made-charlie-different\b', html[disclosure.end():]
    ), 'Disclosure must sit between the introduction and the first section'
    ids = Counter(attrs['id'] for _, attrs in page.starts if 'id' in attrs)
    tocs = re.findall(r'<nav\b[^>]*>(.*?)</nav>', html, re.S)
    tocs = [toc for toc in tocs if '#what-made-charlie-different' in toc]
    assert len(tocs) == 2, 'Both TOCs must link to the first heading'
    for toc in tocs:
        assert re.search(r'href=["\']?#my-takeaways["\']?>[^<]*</a>\s*<ul>\s*<li>\s*<a href=["\']?#learn-constantly["\']?>', toc), (
            'TOC must nest Learn constantly under My takeaways'
        )
        for link in Page(toc).links:
            assert link.startswith('#') and ids[unquote(link[1:])] == 1, f'Invalid TOC target: {link}'
    assert all(count == 1 for count in ids.values()), 'TOC views must not introduce duplicate IDs'


def check_short_post_has_no_toc():
    """Keep the no-heading Dune talk free of either TOC view."""
    html = (ROOT / 'p/ai-fears-dune-themed-talk/index.html').read_text()
    assert 'On this page' not in html and 'TableOfContents' not in html, 'Short post has a TOC'


def check_post_navigation():
    """Check named post navigation against the newest-first archive order."""
    archive = (ROOT / 'archives/index.html').read_text()
    posts = [link for link in Page(archive).links if urlsplit(link).path.startswith('/p/')]
    assert len(posts) >= 3, 'Post navigation needs an interior post and two boundaries'
    nav_pattern = r'<nav\b[^>]*>.*?</nav>'

    for index in (1, 0, len(posts) - 1):
        path = posts[index]
        html = (ROOT / unquote(urlsplit(path).path).lstrip('/') / 'index.html').read_text()
        navs = [
            nav for nav in re.findall(nav_pattern, html, re.S)
            if Page(nav).starts[0][1].get('aria-label') == 'Post navigation'
        ]
        expected = []
        for offset, rel, label in ((-1, 'next', 'Next post'), (1, 'prev', 'Previous post')):
            neighbor = index + offset
            if 0 <= neighbor < len(posts):
                target = posts[neighbor]
                target_page = Page(
                    (ROOT / unquote(urlsplit(target).path).lstrip('/') / 'index.html').read_text()
                )
                expected.append((rel, target, f'{label}: {target_page.h1_texts[0]}'))

        assert len(navs) == 1, f'{path} needs one named post navigation landmark'
        links = re.findall(r'(<a\b[^>]*>)(.*?)</a>', navs[0], re.S)
        assert len(links) == len(expected), f'{path} has the wrong number of neighbor links'
        actual = []
        for start, body in links:
            attrs = Page(start).starts[0][1]
            text = ' '.join(unescape(re.sub(r'<[^>]+>', '', body)).split())
            actual.append((attrs.get('rel'), attrs.get('href'), text))
        assert actual == expected, f'{path} has unexpected neighbors: {actual}'
        assert all(
            'disabled' not in attrs and attrs.get('aria-disabled') != 'true'
            for _, attrs in Page(navs[0]).starts
        ), f'{path} must not render disabled navigation'

    for path in ('index.html', 'posts/index.html', 'archives/index.html', 'cv/index.html'):
        page = Page((ROOT / path).read_text())
        assert not any(
            (tag == 'nav' and attrs.get('aria-label') == 'Post navigation')
            or (tag == 'a' and attrs.get('rel') in {'prev', 'next'} and re.match(
                r'/p/', attrs.get('href', '')
            ))
            for tag, attrs in page.starts
        ), f'{path} must not render post navigation'


check_short_post_has_no_toc()
check_nested_post_toc()
check_post_navigation()

for name in ['index.html', 'posts/index.html', 'tags/index.html', 'archives/index.html', 'cv/index.html', 'p/on-token-budgets/index.html', '404.html']:
    path = ROOT / name
    page = Page(path.read_text())
    assert 'main' in page.ids, f'Missing main content: {name}'
    assert len(page.theme_selects) == 1, f'Expected one native theme select: {name}'
    theme_select = page.theme_selects[0]
    assert theme_select.get('aria-label') and 'hidden' in theme_select, (
        f'Theme select must have an accessible name and start hidden: {name}'
    )
    assert any('marginalia' in r and r.endswith('.css') for r in page.resources), name

talk = Page((ROOT / 'p/ai-fears-dune-themed-talk/index.html').read_text())
assert any(
    frame.get('title') and not frame.get('src')
    and 'https://www.youtube-nocookie.com/embed/d56u3fCJyfc' in frame.get('srcdoc', '')
    for frame in talk.frames
), 'Talk is missing a titled, click-to-load player for d56u3fCJyfc'

podcast = Page((ROOT / 'p/open-source-like-nike/index.html').read_text())
click_destinations = []
for frame in podcast.frames:
    if frame.get('title') and not frame.get('src'):
        placeholder = Page(frame.get('srcdoc', ''))
        assert not placeholder.resources, 'Podcast placeholder loads resources before click'
        click_destinations.extend(urlsplit(link) for link in placeholder.links)
assert any(
    (url.scheme, url.netloc, url.path)
    == ('https', 'www.youtube-nocookie.com', '/embed/aA-pBYxUPgU')
    and parse_qs(url.query) == {'autoplay': ['1'], 'mute': ['1']}
    for url in click_destinations
), f'Podcast click destination is missing muted autoplay: {click_destinations}'

home = ROOT / 'index.html'
page = Page(home.read_text())
assert [text.strip() for text in page.h1_texts] == ['Recent writing'], page.h1_texts
assert not page.has_srcset, 'Homepage srcset is not counted in the resource budget'
resources = set()
fonts = set()
for url in page.resources:
    parsed = urlsplit(url)
    assert not parsed.netloc and not parsed.scheme, f'Unexpected external resource: {url}'
    resource = (ROOT / unquote(parsed.path).lstrip('/')).resolve()
    resources.add(resource)
    if url in page.stylesheets:
        fonts.update(stylesheet_fonts(resource))
expected_fonts = {ROOT / 'fonts' / Path(url).name for url in FONT_URLS}
assert fonts == expected_fonts, (
    f'Missing expected built font URLs: {sorted(expected_fonts - fonts)}; '
    f'unexpected font paths: {sorted(fonts - expected_fonts)}'
)
font_size = 0
for font in fonts:
    assert font.is_file(), f'Missing built font: {font}'
    data = font.read_bytes()
    assert len(data) > 48 and data[:4] == b'wOF2' and int.from_bytes(data[8:12], 'big') == len(data), (
        f'Invalid WOFF2 file: {font}'
    )
    font_size += len(data)
assert font_size <= 40_000, f'Combined font budget exceeded: {font_size} bytes'
size = home.stat().st_size + sum(resource.stat().st_size for resource in resources | fonts)
assert size < 100_000, f'Homepage resource budget exceeded: {size} bytes'
assert len(page.resources) <= 2, page.resources
rss = ET.parse(ROOT / 'index.xml')
assert rss.find('./channel/item/description') is not None, 'Missing RSS descriptions'
# 📰 The AI tag feed has room below the global RSS limit.
tag_feed = ET.parse(ROOT / 'tags/ai/index.xml')
talk_item = next((
    item for item in tag_feed.findall('./channel/item')
    if urlsplit(item.findtext('link', '')).path == '/p/ai-fears-dune-themed-talk/'
), None)
assert talk_item is not None, 'AI tag feed is missing the Dune talk'
description = talk_item.findtext('description', '')
assert (
    'Thanks to everyone who came to Texas Linux Fest and were so gracious with their time. '
    'I hope to see you next year!' in ' '.join(description.split())
    and 'https://www.youtube.com/watch?v=d56u3fCJyfc' in Page(description).links
), 'AI tag feed Dune talk description is missing the final paragraph or YouTube watch link'
print(f'Marginalia homepage: {size:,} bytes (HTML + referenced local assets, including {font_size:,} font bytes)')

tag = (ROOT / 'tags/technology/index.html').read_text()
previews = re.findall(r'<article class=["\']?post-preview["\']?>(.*?)</article>', tag, re.S)
assert any(
    'it’s what you want to make of it' in unescape(paragraph)
    for preview in previews if '/p/ham-radio-faq/' in preview
    for paragraph in re.findall(r'<p>(.*?)</p>', preview, re.S)
), 'Ham Radio FAQ preview needs a readable excerpt with a decoded apostrophe'

error = Page((ROOT / '404.html').read_text())
assert any(
    name == 'meta' and attrs.get('name') == 'robots' and attrs.get('content') == 'noindex'
    for name, attrs in error.starts
), '404 document should be noindex'
assert not any(
    name == 'link' and attrs.get('rel') == 'canonical' for name, attrs in error.starts
), '404 document should not advertise a canonical'

locations = [node.text for node in ET.parse(ROOT / 'sitemap.xml').findall('.//{*}loc')]
assert 'https://major.io/tags/' in locations, 'Tag index missing from sitemap'
assert len(locations) == len(set(locations)), 'Duplicate sitemap locations'
assert not (ROOT / 'categories/index.html').exists(), 'Unexpected categories index. Rebuild with --cleanDestinationDir'
for location in locations:
    url = urlsplit(location)
    assert (url.scheme, url.netloc) == ('https', 'major.io'), location
    assert not url.path.startswith('/categories/'), location
    path = ROOT / unquote(url.path).lstrip('/')
    if url.path.endswith('/'):
        path /= 'index.html'
    assert path.is_file(), f'Missing sitemap target: {location}'
print(f'SEO checks: {len(locations)} sitemap URLs')
