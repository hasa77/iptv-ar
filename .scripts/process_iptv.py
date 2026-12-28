import requests
import re
import gzip
import xml.etree.ElementTree as ET
import os
import json
import tempfile
import time
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape
from collections import defaultdict

M3U_URL = "https://iptv-org.github.io/iptv/languages/ara.m3u"
M3U_OUTPUT = "curated.m3u"
EPG_OUTPUT = "arabic-epg.xml"
EPG_SOURCES = [
    "https://epgshare01.online/epgshare01/epg_ripper_AE1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_ALJAZEERA1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_BEIN1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_SA2.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz",
    "https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz",
    "https://iptv-epg.org/files/epg-jjusdryyee.xml",
]

# Paths
ID_MAP_PATH = os.path.join('resources', 'id_map.json')
LOGO_MAP_PATH = os.path.join('resources', 'logo_map.json')
LOGOS_DIR = os.path.join('resources', 'logos')
EXCLUDE_WORDS_PATH = os.path.join('resources', 'exclude_words.txt')

def strip_quality(s):
    return re.sub(r'(@\S+)|(\s*\(.*\))', '', s or '').strip()

def norm(s):
    s = strip_quality(s)
    s = re.sub(r'^[A-Z]{2}:\.', '', s)   # some guide IDs start with a prefix like "EN:."
    return re.sub(r'[^a-z0-9]', '', s.lower())

def load_id_map():
    if not os.path.exists(ID_MAP_PATH):
        print(f"⚠️ ID MAP NOT FOUND at {ID_MAP_PATH}")
        return {}, set()
    try:
        with open(ID_MAP_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
            blocked = {norm(k) for k, v in data.items() if v == ""}
            valid = {k: v for k, v in data.items() if v != ""}
            return valid, blocked
    except Exception as e:
        print(f"⚠️ Could not read ID map: {e}")
        return {}, set()

def load_logo_map():
    if not os.path.exists(LOGO_MAP_PATH):
        print("⚠️ LOGO MAP NOT FOUND!")
        return {}
    try:
        with open(LOGO_MAP_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"⚠️ Could not read logo map: {e}")
        return {}

def is_image(data):
    """True if the bytes start like a PNG, JPEG, GIF or WebP file."""
    return (data.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF87a', b'GIF89a'))
            or (data[:4] == b'RIFF' and data[8:12] == b'WEBP'))

def download_logos(logo_map):
    if not os.path.exists(LOGOS_DIR):
        os.makedirs(LOGOS_DIR)

    for n_id, url in logo_map.items():
        # Skip real SVG files only, not PNG thumbnails made from them
        if url.split('?')[0].lower().endswith('.svg'): continue
        ext = '.jpg' if ('.jpg' in url.lower() or '.jpeg' in url.lower()) else '.png'
        local_file = os.path.join(LOGOS_DIR, f"{n_id}{ext}")
        # Remove a previously saved file that isn't an image, so it is tried again
        if os.path.exists(local_file):
            with open(local_file, 'rb') as f:
                valid = is_image(f.read(12))
            if not valid:
                print(f"🗑️ Removing bad logo: {n_id}{ext}")
                os.remove(local_file)
        if not os.path.exists(local_file):
            print(f"📥 Downloading logo: {n_id}{ext}")
            download_logo(url, local_file)

def load_exclude_words():
    if not os.path.exists(EXCLUDE_WORDS_PATH): return []
    with open(EXCLUDE_WORDS_PATH, 'r', encoding='utf-8') as f:
        return [line.strip().lower() for line in f if line.strip() and not line.startswith('#')]

LOGO_MAP = load_logo_map()
EXCLUDE_WORDS = load_exclude_words()
ID_MAP, EPG_BLOCKED = load_id_map()

def is_excluded(tvg_id, name=''):
    c_id, c_name = (tvg_id or '').lower(), (name or '').lower()
    n_id, n_name = norm(tvg_id), norm(name)
    forbidden = ('.hk', '.kr', '.dk', '.fi', '.no', '.se', '.be', '.es', '.fr', '.ca', '.gr', '.de', '.cz', '.it', '.us', '.pluto')
    if any(c_id.endswith(s) for s in forbidden): return True
    for word in EXCLUDE_WORDS:
        if word in c_id or word in c_name or word in n_id or word in n_name: return True
    return False

def download_logo(url, local_path):
    try:
        r = requests.get(url, headers={'User-Agent': 'iptv-ar/1.0 (https://github.com/hasa77/iptv-ar)'}, timeout=10)
        if r.status_code != 200:
            print(f"⚠️ Download failed ({r.status_code}) for {url}")
            return False
        if not is_image(r.content):
            print(f"⚠️ Not an image, skipped: {url}")
            return False
        with open(local_path, 'wb') as f:
            f.write(r.content)
        return True
    except Exception as e:
        print(f"⚠️ Download Error: {e}")
    return False

def apply_logo(extinf, tid, tname):
    n = norm(tid)
    for ext in [".png", ".jpg", ".jpeg"]:
        local_path = os.path.join(LOGOS_DIR, f"{n}{ext}")
        if os.path.exists(local_path):
            logo_url = f"https://raw.githubusercontent.com/hasa77/iptv-ar/main/{local_path.replace(os.sep, '/')}"
            return re.sub(r'tvg-logo=\"[^\"]*\"', f'tvg-logo=\"{logo_url}\"', extinf)
    ext_url = LOGO_MAP.get(n)
    if ext_url:
        return re.sub(r'tvg-logo=\"[^\"]*\"', f'tvg-logo=\"{ext_url}\"', extinf)
    return extinf

def fetch_epg(url, path, attempts=3):
    for attempt in range(1, attempts + 1):
        try:
            with requests.get(url, stream=True, timeout=60) as r:
                r.raise_for_status()
                with open(path, 'wb') as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            return
        except requests.RequestException as e:
            if attempt == attempts:
                raise
            print(f"    ⚠️ Attempt {attempt} failed ({e}), retrying...")
            time.sleep(10)

def iter_epg(path):
    """Yield <channel> and <programme> elements one at a time, freeing each after use."""
    with open(path, 'rb') as f:
        gzipped = f.read(2) == b'\x1f\x8b'
    with (gzip.open if gzipped else open)(path, 'rb') as f:
        context = ET.iterparse(f, events=('start', 'end'))
        _, root = next(context)
        try:
            for event, el in context:
                if event == 'end' and el.tag in ('channel', 'programme'):
                    yield el
                    root.clear()
        except ET.ParseError as e:
            # Extra content after the closing tag: the guide before it was read in full
            if not str(e).startswith('junk after document element'):
                raise
            print(f"    ⚠️ Ignoring extra content at the end of the feed ({e})")

def is_current(stop, now):
    """True if a guide time such as '20261226180000 +0000' is still in the future."""
    try:
        return datetime.strptime(stop, '%Y%m%d%H%M%S %z') > now
    except (TypeError, ValueError):
        return False

def load_epg_channels(folder):
    """Index every feed. EPG_SOURCES order is the order of preference."""
    index = defaultdict(list)   # normalised ID -> [(feed number, ID), ...]
    live, on_now, paths = set(), {}, {}
    now = datetime.now(timezone.utc)
    for i, url in enumerate(EPG_SOURCES):
        name = url.split('/')[-1]
        print(f"📥 Loading EPG: {name}")
        path = os.path.join(folder, f"{i}.xml")
        try:
            fetch_epg(url, path)
            ids, feed_live, feed_now = [], set(), {}
            for el in iter_epg(path):
                if el.tag == 'channel':
                    if el.get('id'):
                        ids.append(el.get('id'))
                elif is_current(el.get('stop'), now):
                    cid = el.get('channel')
                    feed_live.add((i, cid))
                    if not is_current(el.get('start'), now):
                        feed_now[(i, cid)] = el.findtext('title') or ''
        except Exception as e:
            print(f"[EPG ERROR] Failed to load {url}: {e}")
            continue
        paths[i] = path
        live |= feed_live
        on_now.update(feed_now)
        for cid in ids:
            index[norm(cid)].append((i, cid))
        print(f"    ✅ {len(ids)} channels")
    return index, live, on_now, paths

def choose_epg(index, live, keys):
    """First match with current listings, otherwise the first match at all."""
    found = [c for key in keys for c in index.get(key, [])]
    return next((c for c in found if c in live), found[0] if found else None)

def report_choice(name, choice, index, on_now):
    """Show in the log where another feed disagrees about what is on now."""
    others = [c for c in index.get(norm(choice[1]), [])
              if c != choice and c in on_now and on_now[c] != on_now.get(choice)]
    if not others:
        return
    print(f"🔎 {name}")
    for feed, cid in [choice] + others:
        mark = "USING" if (feed, cid) == choice else "other"
        print(f"    {mark}: {EPG_SOURCES[feed].split('/')[-1]} → {on_now.get((feed, cid), '(nothing)')}")

def load_programmes(paths, chosen):
    """Keep each channel's programmes from its chosen feed only."""
    programmes = defaultdict(list)
    cutoff = datetime.now(timezone.utc) - timedelta(days=2)   # drop older listings
    for i, path in paths.items():
        for el in iter_epg(path):
            if (el.tag == 'programme' and chosen.get(el.get('channel')) == i
                    and is_current(el.get('stop'), cutoff)):
                el.tail = None
                programmes[el.get('channel')].append(ET.tostring(el, encoding='unicode'))
    return programmes

def build(folder):
    download_logos(LOGO_MAP)

    index, live, on_now, epg_paths = load_epg_channels(folder)
    id_map_norm = {norm(k): v for k, v in ID_MAP.items()}

    print("\n📡 Fetching M3U...")
    r = requests.get(M3U_URL, timeout=30)
    r.raise_for_status()
    lines = r.text.splitlines()

    kept, chosen = [], {}   # chosen: guide ID -> feed number
    matched_count = 0
    blocked_count = 0
    unmatched = []

    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.startswith('#EXTINF'):
            i += 1
            continue

        # Some channels have #EXTVLCOPT lines between #EXTINF and the address: keep them all
        extinf = line
        i += 1
        entry = []
        while i < len(lines) and not lines[i].startswith('#EXTINF'):
            entry.append(lines[i])
            i += 1
            if entry[-1].strip() and not entry[-1].startswith('#'):
                break
        url = "\n".join(entry)

        tid = re.search(r'tvg-id="([^"]*)"', extinf).group(1)
        tname = re.search(r'tvg-name="([^"]*)"', extinf).group(1) if 'tvg-name="' in extinf else ''
        n = norm(tid)

        # No ID: check the channel's displayed name against the block words instead
        if not tid and not tname:
            tname = extinf.rsplit('"', 1)[-1].lstrip(' ,')

        if is_excluded(tid, tname):
            continue

        # BLOCKED CHANNEL → NO EPG
        if n in EPG_BLOCKED:
            blocked_count += 1
            extinf = apply_logo(extinf, tid, tname)
            kept.append((extinf, url))
            continue

        # MATCHING: the channel's own ID first, then your id_map entry
        keys = [n]
        if n in id_map_norm:
            keys.append(norm(id_map_norm[n]))
        choice = choose_epg(index, live, keys)

        # BLOCK EPG ID ITSELF
        if choice and norm(choice[1]) in EPG_BLOCKED:
            choice = None

        if choice:
            feed, epg_id = choice
            chosen.setdefault(epg_id, feed)
            extinf = re.sub(r'tvg-id="[^"]*"', f'tvg-id="{epg_id}"', extinf)
            matched_count += 1
            report_choice(extinf.rsplit('"', 1)[-1].lstrip(' ,'), choice, index, on_now)
        else:
            unmatched.append((extinf.rsplit('"', 1)[-1].lstrip(' ,'), tid))

        extinf = apply_logo(extinf, tid, tname)
        kept.append((extinf, url))

    print("📺 Collecting programmes...")
    epg_progs = load_programmes(epg_paths, chosen)
    epg_needed = set(chosen)

    # OUTPUT
    with open(M3U_OUTPUT, 'w', encoding='utf-8') as f:
        f.write('#EXTM3U\n')
        for extinf, url in kept:
            f.write(f"{extinf}\n{url}\n")

    with open(EPG_OUTPUT, 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="utf-8"?>\n<tv>\n')
        for eid in sorted(epg_needed):
            safe = escape(eid, {'"': '&quot;'})
            f.write(f'  <channel id="{safe}"><display-name>{safe}</display-name></channel>\n')
        for eid in sorted(epg_needed):
            for prog in epg_progs.get(eid, []):
                f.write(f'  {prog}\n')
        f.write('</tv>\n')

    print(f"\n✅ Created {M3U_OUTPUT}")
    print(f"✅ Created {EPG_OUTPUT} ({matched_count} channels with EPG)")
    print(f"🚫 Blocked EPG for {blocked_count} channels")
    print(f"::group::❌ {len(unmatched)} channels without EPG match")
    for name, tid in sorted(unmatched):
        print(f"   {name}  |  {tid}")
    print("::endgroup::")

def main():
    with tempfile.TemporaryDirectory() as folder:
        build(folder)

if __name__ == '__main__':
    main()
