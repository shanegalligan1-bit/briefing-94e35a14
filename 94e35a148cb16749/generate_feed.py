#!/usr/bin/env python3
"""
Regenerate feed.xml from episodes_manifest.json.
Run this from the repo root after adding a new episode's mp3 + manifest entry.

Usage: python3 generate_feed.py <base_url>
  base_url example: https://USERNAME.github.io/REPO/SLUG
"""
import json
import os
import sys
import email.utils
from xml.sax.saxutils import escape, unescape


def x(text):
    """XML-escape text (&, <, >) without double-escaping already-escaped input.

    A bare '&' (e.g. "R&D") makes the whole feed invalid XML, and Apple Podcasts
    then refuses it with 'server or feed cannot be found'.
    """
    return escape(unescape(str(text)))

CHANNEL_TITLE = "Shane's Daily Briefing (Private)"
CHANNEL_DESC = "A private daily news briefing: AI/Anthropic, AI industry news, world news, Ireland, Central Oregon, and sports (Man Utd, Seahawks). Not intended for public distribution."
CHANNEL_LANG = "en-us"
CHANNEL_AUTHOR = "sgalligan"

ITEM_TEMPLATE = """    <item>
      <title>{title}</title>
      <description>{description}</description>
      <link>{page_url}</link>{notes}{transcript}
      <pubDate>{pubDate}</pubDate>
      <enclosure url="{audio_url}" length="{size_bytes}" type="audio/mpeg" />
      <guid isPermaLink="false">{guid}</guid>
      <itunes:duration>{duration}</itunes:duration>
      <itunes:explicit>false</itunes:explicit>
    </item>"""

FEED_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>{channel_title}</title>
    <link>{base_url}</link>
    <language>{lang}</language>
    <description>{description}</description>
    <itunes:author>{author}</itunes:author>
    <itunes:explicit>false</itunes:explicit>
    <itunes:category text="News" />
    <atom:link href="{feed_url}" rel="self" type="application/rss+xml" />
{items}
  </channel>
</rss>
"""


SCRIPTS_DIR = os.path.join("..", "pipeline", "scripts")


def show_notes(ep, page_url):
    """Episode notes: the summary, a read-along link, then the full script as text.

    Lets any podcast app show the words, even one that ignores <podcast:transcript>.
    """
    path = os.path.join(SCRIPTS_DIR, f"{ep['date']}.txt")
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        paras = [" ".join(p.split()) for p in f.read().split("\n\n") if p.strip()]
    if not paras:
        return ""
    html = [f"<p>{x(ep['description'])}</p>",
            f'<p><a href="{x(page_url)}">Read along with captions</a></p>',
            "<p><strong>Transcript</strong></p>"]
    html += [f"<p>{x(p)}</p>" for p in paras]
    body = "".join(html).replace("]]>", "]]&gt;")
    return f"\n      <content:encoded><![CDATA[{body}]]></content:encoded>"


def transcript_tag(ep, base_url):
    """<podcast:transcript> for episodes whose timed captions (WebVTT) exist."""
    rel = ep.get("transcript")
    if not rel or not os.path.exists(rel):
        return ""
    return (f'\n      <podcast:transcript url="{x(base_url + "/" + rel)}" '
            f'type="text/vtt" language="en" />')


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 generate_feed.py <base_url>", file=sys.stderr)
        sys.exit(1)
    base_url = sys.argv[1].rstrip("/")
    feed_url = f"{base_url}/feed.xml"

    with open("episodes_manifest.json", encoding="utf-8") as f:
        episodes = json.load(f)

    # Newest first
    episodes_sorted = sorted(episodes, key=lambda e: e["date"], reverse=True)

    items_xml = []
    for ep in episodes_sorted:
        audio_url = f"{base_url}/episodes/{ep['filename']}"
        page_url = f"{base_url}/read.html?d={ep['date']}"
        items_xml.append(ITEM_TEMPLATE.format(
            title=x(ep["title"]),
            description=x(ep["description"]),
            page_url=x(page_url),
            notes=show_notes(ep, page_url),
            transcript=transcript_tag(ep, base_url),
            pubDate=ep["pubDate"],
            audio_url=x(audio_url),
            size_bytes=ep["size_bytes"],
            guid=x(audio_url),
            duration=ep["duration"],
        ))

    feed = FEED_TEMPLATE.format(
        channel_title=x(CHANNEL_TITLE),
        base_url=base_url,
        lang=CHANNEL_LANG,
        description=x(CHANNEL_DESC),
        author=CHANNEL_AUTHOR,
        feed_url=feed_url,
        items="\n".join(items_xml),
    )

    with open("feed.xml", "w", encoding="utf-8") as f:
        f.write(feed)
    print(f"Wrote feed.xml with {len(episodes_sorted)} episode(s), base_url={base_url}")


if __name__ == "__main__":
    main()
