---
name: youtube-summary
description: Summarize a YouTube video. Use when the user shares a YouTube link (youtube.com/watch, youtu.be, /shorts/, /embed/) or video id and wants a summary, transcript, key takeaways, chapter breakdown, or "what is this video about". Fetches the transcript + metadata, then writes the summary.
---

# YouTube Summary

Fetch a YouTube video's transcript and metadata, then write a summary.

## Steps

1. **Fetch.** Run the bundled script with the URL or video id:

   ```bash
   python3 .claude/skills/youtube-summary/scripts/fetch_transcript.py "<url-or-id>"
   ```

   - Add `--lang es` (etc.) to prefer a non-English transcript.
   - Add `--json` if you want structured output to post-process.
   - The script needs only the Python standard library. It will *use*
     `youtube-transcript-api` if installed (`pip install youtube-transcript-api`),
     but never requires it.

2. **Read the output.** It always prints title, author, duration, chapters
   (parsed from the description), and the description. The transcript follows
   under the `===` divider — or a `TRANSCRIPT: NOT AVAILABLE` notice.

3. **Summarize.** Write the summary from the transcript when present; otherwise
   from the title + chapters + description, and **say so** ("based on the
   video's chapters/description, since the transcript wasn't retrievable").

   Default format, unless the user asks for something else:
   - One- or two-sentence **TL;DR** of what the video is about.
   - **Key points** as a tight bullet list (group by chapter for long videos).
   - A closing line on who it's for / the main takeaway.

   Keep it faithful to the source — don't invent specifics that aren't in the
   fetched content. Scale length to the video: a few bullets for a short, a
   chapter-by-chapter breakdown for a long talk.

## How fetching works (and failure modes)

The script tries, in order:

1. `youtube-transcript-api` (best when `youtube.com` is directly reachable).
2. **InnerTube fallback** over `youtubei.googleapis.com`: `/player` (IOS client)
   for metadata, `/next` (WEB client) for the video's own transcript params,
   then `/get_transcript` for the text.

If **no transcript** comes back, it's usually one of:

- The video genuinely has no captions (no auto-captions either).
- A **restricted network/allowlist** blocks `youtube.com` and/or gates the
  `get_transcript` endpoint (common on locked-down CI/cloud runners). Metadata
  via `/player` may still succeed even when the transcript doesn't.

In all of these cases the script still returns title + chapters + description,
which is normally enough to produce a useful summary. Summarize from that and
note the limitation rather than failing.

## Tips

- `--json` gives `{title, author, length_seconds, chapters, transcript,
  transcript_available, ...}` for programmatic use or batching.
- For very long transcripts, summarize chapter-by-chapter to stay faithful.
- The public InnerTube key in the script is the standard one YouTube ships in
  its web config; if requests start failing, refreshing it may help.
