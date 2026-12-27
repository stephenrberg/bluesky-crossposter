This is a massive fork from The Bluesky Crossposter available at [https://github.com/Linus2punkt0/bluesky-crossposter](https://github.com/Linus2punkt0/bluesky-crossposter)

The changes are as follows:

- Tumblr, Threads and Instagram outputs supported (provide api keys in the relevent settings)
- Threads and instagram need to have a place to upload content to - You can use S3 buckets on AWS and the free tier should be enough (Theres also Cloud Flare R2 support but it tends to get blocked)
- Pillow needed to do the resizing and blur boxing for instagram as they have stricter content aspect ratios for images
- Twitter no longer uses api and instead uses puppeteer (naughty). Provide cookes from a valid session and it should look after itself
- Twitter keeps at most three hashtags per tweet by trimming a standalone trailing hashtag block; inline hashtags are never removed, even if they already exceed three.
- Can provide Pushover api keys and it will ping you if any outputs fall over (with a 1hr cooldown on post reports)
- Other change is that on other outputs it automatically removes any bluesky hashtags (tags ending in sky)
- First hashtag in a post is used as the topic on Threads (and the rest of the tags are removed)
- If you have trouble send me a message on something and I can help you out maybe [https://www.stephenrberg.com/](https://www.stephenrberg.com/)

I have also hacked on the letterboxd-bluesky-poster so it supports serializd and backloggd if you are interested [https://github.com/stephenrberg/bluesky-review-poster](https://github.com/stephenrberg/bluesky-review-poster)

The Bluesky Crossposter is a python application that automatically takes post from one service (Bluesky) and posts them to one or more other services (Mastodon, Twitter, Instagram, Threads). The application can handle posts, threads, quote posts*, reposts**, deletes, media (including alt text) and privacy settings***

**Quote posts only work fully on your own posts, as other's posts don't necessarily exist on the target service. Otherwise posts will be sent as a post with an included link (if enabled in settings). They also don't work on Mastoon, since Mastodon doesn't have a quote post function, so there they will be converted to replies (if qoute of yourself) or a post with a url (if quote of someone else).*

***Reposts on twitter are disabled by default as this requires the paid version of the API*

****More information futher down.*

# Setup

To get started, make copies of the txt-files in the settings folder with .py file endings. Input the necessary information in each file, most importantly the necessary keys and passwords in auth.py.

In settings.py you can configure the poster to work the way you want it, setting what inputs and outputs to use, how mentions and quote posts are handled etc. Finally set up a way for the code to be run periodically, for example a cronjob running every five or ten minutes.

When first run, or run without a database file, all posts within the timelimit set by postTimeLimit in settings/settings.py will be posted. If you have used a previous version of the crossposter, place database.json-file in the db folder, and it will be converted to the new format upon first run.

## Allowed mentions (Bluesky input)

Create `db/mentions.json` (path set by `mentions_path` in paths.py) to allow crossposting of posts that mention specific users. The file is read once, the first time it is needed. Keys are Bluesky handles (or DIDs), and values are either one string used on every service, or an object with a username per service (services: `twitter`, `mastodon`, `bluesky`, `tumblr`, `instagram`, `threads`). A service missing from an object is skipped for any post mentioning that user (the post still goes to the other services). Use a plain string if you want the same value everywhere.

```json
{
    "alice.bsky.social": {"mastodon": "@alice@mastodon.social", "twitter": "@alice_tw"},
    "bob.bsky.social": "Bob"
}
```

Mentions of users in the map are replaced with the mapped username before crossposting, but only in posts that are part of your own thread (not replies, at any depth, to other people's posts). Any other mention is handled according to the `mentions` setting, which by default skips the post.

## Running with Docker

The included Dockerfile and docker-compose file can be used to run the service in a docker container. Configuration options can be set in the docker-compose file, added to an .env file (see env.example) or injected as environment variables in some other way. An additional configuration option, RUN_INTERVAL, is provided to set the interval in seconds for which to check for new posts.

### Preview and replay

Compose enables the preview dashboard by default. Open `http://<container-host>:8099/`
to replay up to 50 recent posts from the configured Bluesky or Mastodon input.
Set `ENABLE_PREVIEW_UI=false` to disable it, or set `PREVIEW_PORT` to change the
listening and published port. The dashboard can also be accessed through a
reverse proxy.

Replay reads the source and may authenticate to it, but does not publish posts,
upload media, or update the post database. It applies the configured output and
privacy filters. Scheduled polling continues independently during replay.
Review-site links are shown as part of their original source
posts; this repository does not fetch those sites' RSS feeds directly. Preview
media is temporary and is cleared by the next replay.
The platform checkboxes filter displayed cards. URL previews only prepare the
selected platforms; preview the URL again after selecting additional ones.
Raw previews omit credentials; IDs and upload URLs that would only exist after
publishing are represented by placeholders or local preview URLs.

Preview link cards fetch public page metadata from linked sites, which can see
the server's IP address. Fetches time out and failures are cached in memory
alongside successful cards until the preview server restarts or the cache fills.
Private-network link targets are not fetched. Set `PREVIEW_<PLATFORM>_HANDLE`
in `settings/auth.py` to configure card handles, where the platform is
`TWITTER`, `MASTODON`, `THREADS`, `TUMBLR`, `INSTAGRAM`, or `BLUESKY`.
Rebuild the container after changing these values. Display names and avatars
can still be configured with the `PREVIEW_<PLATFORM>_DISPLAY_NAME` and
`PREVIEW_<PLATFORM>_AVATAR` environment variables (avatars use HTTP(S) URLs).
`REBUILD.ps1` preserves the container's other auth settings and copies these
preview handles from the local auth file.
When no preview handle is set, the
configured Bluesky handle, Mastodon handle/instance, or Tumblr blog name is used
for its respective platform when available.
For Bluesky input, the source author's display name and avatar are used as
fallbacks on preview cards; destination handles are not inferred from Bluesky.
Avatar URLs are loaded by the browser and therefore disclose its IP address to
the image host. A missing or failed avatar falls back to an initial.
X cards hide a trailing URL when its link card is shown; the original
text remains in the raw payload and character count.
Mastodon cards shorten displayed links and show a trailing hashtag-only line as
chips; the full links and original post text are preserved.
Tumblr previews place photo media before the caption and link images to the
source URL when available. The publisher does not explicitly set a photo
click-through URL on Tumblr.
Instagram previews display the processed upload's aspect ratio without a
second crop.
Bluesky's raw preview uses the fetched image URL as the external thumbnail
placeholder; the actual published post uploads its own image blob.

The dashboard has **no authentication** and can expose post content and payloads
to anyone who can reach it. Restrict its port or reverse proxy to trusted users.

**NOTE!** I am not 100% sure if i have hacked on the docker files enough you might need to manually install extra modules just see what it complains about. I am pretty sure it just needs pillow and puppeteer

## Privacy settings

Every service manages post privacy differently. Most notably, Mastodon limits who can view posts, while Bluesky and Twitter limits who can interact. There are several options for privacy settings for posts, with the default being "inherit". When mastodon_visibility and/or allow_reply is set to inherit, the poster will try to translate the settings from the input source to the most closely resembling setting for the output. Exakt behavior can be tweaked in settings. This is the default:

### Bluesky -> Crossposter

| Bluesky   | Crossposter |
| --------- | ----------- |
| Everybody | Public      |
| Nobody    | Mentioned   |
| Followers | Followers   |
| Following | Following   |
| Mentioned | Mentioned   |

### Crossposter -> Outputs

| Crossposter | Mastodon | Twitter   | Bluesky    | Instagram | Threads   | Tumbler   |
| ----------- | -------- | --------- | ---------- | --------- | --------- | --------- |
| Public      | Public   | Everybody | Everybody  | Everybody | Everybody | Everybody |
| Following   | Private  | Following | Following  | ???       | ???       | ???       |
| Followers   | Private  | Following | Following* |           |           |           |
| Unlisted    | Unlisted | Following | Following  |           |           |           |
| Mentioned   | Private  | Mentioned | Mentioned  |           |           |           |

*Though Bluesky has a setting for only letting followers reply, it can for some reason not be set using the API. Keeping the option in case this changes.

---
