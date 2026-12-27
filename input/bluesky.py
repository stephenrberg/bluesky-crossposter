import arrow
from types import SimpleNamespace
from atproto import exceptions as atproto_exceptions
from main.functions import logger
from main.bluesky_url import PreviewRequestError, parse_post_url
from settings.auth import BSKY_HANDLE
from settings.paths import *
from settings import settings
from main.connections import bsky_connect
from main.post import Post
from main.db import database
from main import mentions as mentioned
# Getting posts from bluesky

MENTION_SERVICES = ["twitter", "mastodon", "bluesky", "tumblr", "instagram", "threads"]


# Getting the most recent posts from the account's feed (used for normal runs and replays)
def get_feed_statuses(bsky, dry_run, count):
    profile_feed = bsky.app.bsky.feed.get_author_feed(
        {'actor': BSKY_HANDLE, 'limit': 100} if dry_run else {'actor': BSKY_HANDLE}
    )
    statuses = profile_feed.feed
    if dry_run:
        statuses = [status for status in statuses if status.post.author.handle == BSKY_HANDLE]
        cursors = set()
        while len(statuses) < count and profile_feed.cursor:
            cursor = profile_feed.cursor
            if cursor in cursors:
                raise RuntimeError("Bluesky feed returned a repeated cursor")
            cursors.add(cursor)
            profile_feed = bsky.app.bsky.feed.get_author_feed(
                {'actor': BSKY_HANDLE, 'limit': 100, 'cursor': cursor}
            )
            statuses.extend(status for status in profile_feed.feed if status.post.author.handle == BSKY_HANDLE)
        statuses = statuses[:count]
    return statuses


# Fetching a single post from a bsky.app URL or at:// URI, wrapped so it can be processed like a feed status
def get_url_status(bsky, url):
    actor, rkey = parse_post_url(url)
    did = actor if actor.startswith("did:") else resolve_handle(bsky, actor)
    uri = f"at://{did}/app.bsky.feed.post/{rkey}"
    try:
        posts = bsky.app.bsky.feed.get_posts({'uris': [uri]}).posts
    except atproto_exceptions.BadRequestError as exc:
        raise PreviewRequestError(404, "Bluesky post could not be found") from exc
    if not posts:
        raise PreviewRequestError(404, "Bluesky post could not be found")
    post = posts[0]
    if post.author.handle != BSKY_HANDLE:
        raise PreviewRequestError(404, "Bluesky post was not written by the configured account")
    return SimpleNamespace(post=post, reason=None, reply=None)


def resolve_handle(bsky, handle):
    try:
        return bsky.com.atproto.identity.resolve_handle({'handle': handle}).did
    except atproto_exceptions.BadRequestError as exc:
        raise PreviewRequestError(404, f"Could not resolve Bluesky handle {handle}") from exc


def get_posts(dry_run=False, count=5, url=None):
    bsky = bsky_connect(dry_run=True) if dry_run else bsky_connect()
    posts = []
    if url is not None:
        statuses = [get_url_status(bsky, url)]
    else:
        statuses = get_feed_statuses(bsky, dry_run, count)
    for status in statuses:
        post_id = status.post.cid
        uri = status.post.uri
        # If the post was not written by the account that posted it, it is a repost from another account and is skipped.
        if status.post.author.handle != BSKY_HANDLE:
            continue
        # Checking if the post has "indexe_at" set, meaning it is a repost.
        repost = False
        created_at = get_date(status.post.record.created_at.split(".")[0])
        if hasattr(status.reason, "indexed_at"):
            repost = True
            created_at = get_date(status.reason.indexed_at.split(".")[0])
        # Checking if post is outside time limit
        if not dry_run and not created_at > database.get_post_time_limit():
            continue
        # Checking if the status has already been posted to all required services (as well as adding it to the database)
        if not dry_run and database.posted(post_id, uri = uri) and not repost:
            continue
        # Checking if this is a repost of a post that can't be reposted because it has previously failed of been skipped
        if not dry_run and repost and database.not_posted(post_id):
            continue
        # Facets contains things like urls and mentions, which need to be deal with.
        # send_mention is used to keep track of if the mention-settings says for the post to be posted or not.
        # Default is True, because if nobody is mentioned it should be posted.
        text = status.post.record.text
        mentioned_users = []
        mentions = {}
        urls = []
        tags = []
        # A post is part of the account's own thread if it is not a reply, or if every post above it in the thread was written by the account.
        # The root uri contains the did of the author, so a root from someone else is ruled out without an extra request.
        reply_ref = status.post.record.reply
        own_thread = not reply_ref or reply_ref.root.uri.startswith(f"at://{status.post.author.did}/")
        # The full chain is only fetched if the post has a mention that could be affected.
        if own_thread and reply_ref and status.post.record.facets and any(
                f.features[0].py_type == "app.bsky.richtext.facet#mention" for f in status.post.record.facets):
            own_thread = bsky.is_own_chain(uri, status.post.author.did)
        if status.post.record.facets:
            # Sometimes bluesky shortens URLs and in that case they need to be restored before crossposting
            # (Also using this function to fetch hashtags)
            text, urls, tags = restore_urls(status.post.record)
            # Retrieving list of mentioned users
            mentioned_users, mentions, text, urls = parse_facets(status.post.record, text, urls, own_thread)
        # Sometimes posts have included links that are not included in the actual text of the post. This adds adds that back.
        if status.post.embed and hasattr(status.post.embed, "external") and hasattr(status.post.embed.external, "uri") and status.post.embed.external.uri not in text:
            text += '\n'+status.post.embed.external.uri
            urls.append(status.post.embed.external.uri)
        if mentioned_users and settings.mentions == "skip":
            continue
        # Setting reply_to_user to the same as user handle and only changing it if the post is an actual reply.
        # Later a check is performed to if the variable is the same as the user handle, so only
        # posts that are not replies, and posts that are part of a thread are posted.
        reply_to_user = BSKY_HANDLE
        reply_id = ""
        # Checking if post is regular reply
        if status.post.record.reply:
            reply_id = status.post.record.reply.parent.cid
            # Poster will try to fetch reply to-username the "ordinary" way, 
            # and if it fails, it will try getting the entire thread and
            # finding it that way
            try:
                reply_to_user = status.reply.parent.author.handle
            except:
                reply_to_user = bsky.get_reply_to_user(status.post.record.reply.parent)
        # If post is a reply to another user, it is skipped
        if reply_to_user != BSKY_HANDLE:
            continue
        quoted_id = ""
        quote_url = ""
        # Checking if post is a quote post. Posts with references to feeds look like quote posts but aren't, and so will fail on missing attribute.
        # Since quote posts can give values in two different ways it's a bit of a hassle to double check if it is an actual quote post,
        # so instead I just try to run the function and if it fails I skip the post
        # If there is some reason you would want to crosspost a post referencing a bluesky-feed that I'm not seeing, I might update this in the future.
        if status.post.embed and hasattr(status.post.embed, "record"):
            try:
                quoted_user, quoted_id, quote_url, open = get_quote_post(status.post.embed.record)
            except:
                logger.debug(status)
                logger.info(f"Could not get post quoted in {post_id}")
                continue
            # If post is a quote post of a post from another user, and quote-posting is disabled in settings
            # or the post is not open to users not logged in, the post will be skipped
            if quoted_user != BSKY_HANDLE and (not settings.quote_posts or not open):
                continue
            # If the post is a quote of user account, the url to the post is removed (if it was included).
            # instead the version of the post from twitter or mastodon will be referenced.
            elif quoted_user == BSKY_HANDLE:
                text = text.replace(quote_url, "")
        # Checking who is allowed to reply to the post
        privacy_setting = get_privacy(status.post.threadgate)
        # Fetching images and video if there are any in the post
        image_data = ""
        video_data = {}
        media = {}
        if status.post.embed and hasattr(status.post.embed, "images"):
            image_data = status.post.embed.images
        elif status.post.embed and hasattr(status.post.embed, "media") and hasattr(status.post.embed.media, "images"):
            image_data = status.post.embed.media.images
        elif  status.post.record.embed and (hasattr(status.post.record.embed, "video") \
            or (hasattr(status.post.record.embed, "media") and hasattr(status.post.record.embed.media, "video"))):
            video_data = get_video_data(status)
            media = {
                "type": "video",
                "items": [video_data]
            }
            logger.debug(f"Found video: {video_data}")
        if image_data:
            images = []
            for image in image_data:
                images.append({"url": image.fullsize, "alt": image.alt})
            media = {
                "type": "image",
                "items": images
            }

        embed_dict = {}
        bsky_embed = getattr(status.post, "embed", None)
        if not bsky_embed and hasattr(status.post, "record"):
            bsky_embed = getattr(status.post.record, "embed", None)

        if bsky_embed:
            # Check properties dynamically to account for both raw record objects and hydrated view variations
            embed_type = getattr(bsky_embed, "py_type", "") or getattr(bsky_embed, "$type", "")
            
            # Use .startswith() to correctly intercept variants like 'app.bsky.embed.external#view'
            if embed_type and embed_type.startswith("app.bsky.embed.external"):
                external = getattr(bsky_embed, "external", None)
                if external:
                    cid_hash = None
                    constructed_thumb_url = None
                    thumb_obj = getattr(external, "thumb", None)
                    
                    if thumb_obj:
                        # CASE 1: The thumbnail is already a view-ready string URL (e.g. from App View)
                        if isinstance(thumb_obj, str):
                            constructed_thumb_url = thumb_obj
                        # CASE 2: The thumbnail is a raw cryptographic Blob reference object
                        else:
                            cid_hash = getattr(thumb_obj, "cid", None)
                            if not cid_hash and hasattr(thumb_obj, "ref"):
                                cid_hash = str(getattr(thumb_obj.ref, "link", ""))
                            
                            author_did = getattr(status.post.author, "did", None)
                            if cid_hash and author_did:
                                constructed_thumb_url = f"https://bsky.social/xrpc/com.atproto.sync.getBlob?did={author_did}&cid={cid_hash}"

                    embed_dict = {
                        "$type": "app.bsky.embed.external",
                        "external": {
                            "uri": getattr(external, "uri", None),
                            "thumb": constructed_thumb_url
                        }
                    }

        post_info = {
            "post_id": post_id,
            "text": text,
            "urls": urls,
            "tags": tags,
            "mentions": mentions,
            "reply_id": reply_id,
            "quote_id": quoted_id,
            "quote_url": quote_url,
            "media": media,
            "embed": embed_dict, # Successfully populated mapping object dictionary
            "language": status.post.record.langs,
            "privacy": privacy_setting,
            "repost": repost,
            "created_at": created_at
        }
        if dry_run:
            post_info["preview_author"] = {
                "handle": status.post.author.handle,
                "display_name": getattr(status.post.author, "display_name", None),
                "avatar": getattr(status.post.author, "avatar", None),
            }
        logger.debug(post_info)
        posts.append(post_info)
    posts = sorted(posts, key=lambda d: d['created_at'])
    post_dict = {}
    for post in posts:
        post_dict[post["post_id"]] = Post(post)
    return post_dict


# Sometimes the date string is given in a different format, this is dealt with here.
def get_date(date_string):
    date_in_format = 'YYYY-MM-DDTHH:mm:ss'
    try:
        date = arrow.get(date_string, date_in_format)
    except:
        date = arrow.get(date_string, date_in_format+"ZZ")
    return date


def get_privacy(threadgate):
        if threadgate is None:
            return "public"
        if not threadgate.record.allow or len(threadgate.record.allow) == 0:
            return "mentioned"
        # For some reason the threadgate rule is not always stored the same way, because of course it's not.
        try:
            threadgate_type = threadgate.record.allow[0]["$type"]
        except:
            threadgate_type = threadgate.record.allow[0].py_type
        if threadgate_type == "app.bsky.feed.threadgate#followerRule":
            return "followers"
        elif threadgate_type == "app.bsky.feed.threadgate#followingRule":
            return "following"
        elif threadgate_type == "app.bsky.feed.threadgate#mentionRule":
            return "mentioned"
        else:
            logger.error("Couldn't parse privacy settings, setting it to public.")
            logger.debug(threadgate)
            return "public"


# Function for restoring shortened URLS
def restore_urls(record):
    urls = []
    tags = []
    text = record.text
    encoded_text = text.encode("UTF-8")
    for facet in record.facets:
        if facet.features[0].py_type == "app.bsky.richtext.facet#tag":
            tags.append(facet.features[0].tag)
        if facet.features[0].py_type != "app.bsky.richtext.facet#link":
            continue
        url = facet.features[0].uri
        urls.append(url)
        # The index section designates where a URL starts end ends. Using this the exact
        # string representing the URL in the post can be identified, and replace it with the actual URL.
        start = facet.index.byte_start
        end = facet.index.byte_end
        section = encoded_text[start:end]
        shortened = section.decode("UTF-8")
        text = text.replace(shortened, url)
    return text, urls, tags

# Function for retrieving users and urls from facets, and converting the user to whatever format is selected in settings
def parse_facets(record, text, urls, own_thread):
    users = []
    mentions = {}
    # The byte indexes of facets refer to the original text, not the one where urls have been restored
    encoded_text = record.text.encode("UTF-8")
    for facet in record.facets:
        if facet.features[0].py_type != "app.bsky.richtext.facet#mention":
            continue
        # The index section designates where a username starts end ends. Using this the exact
        # string representing the user in the post can be identified, and replace it with the corrected value
        start = facet.index.byte_start
        end = facet.index.byte_end
        username = encoded_text[start:end]
        username = username.decode("UTF-8")
        # Users in the mention map are replaced with their username for each service when posting,
        # but only if the post is part of the account's own thread.
        if own_thread:
            replacements = mentioned.lookup(username, facet.features[0].did, MENTION_SERVICES)
            if replacements:
                mentions[username] = replacements
                continue
        # Removing @ in the beginning of username if mentions are set to "strip"
        if settings.mentions == "strip":
            text = text.replace(username, username.replace("@", ""))
        # Switching out username for url to user if mentions are set to "url"
        if settings.mentions == "url":
            base_url = "https://bsky.app/profile/"
            did = facet.features[0].did
            url = base_url + did
            urls.append(url)
            text = text.replace(username, url)
            username = url
        users.append(username)
    return users, mentions, text, urls


# Quoted posts can be stored in several different ways for some reason. 
# This function checks which one is used and fetches information accordingly.
def get_quote_post(post):
    open = True
    if isinstance(post, dict):
        user = post["record"]["author"]["handle"]
        cid = post["record"]["cid"]
        uri = post["record"]["uri"]
        labels = post["record"]["author"]["labels"]
    elif hasattr(post, "author"):
        user = post.author.handle
        cid = post.cid
        uri = post.uri
        labels = post.author.labels
    else:
        user = post.record.author.handle
        cid = post.record.cid
        uri = post.record.uri
        labels = post.record.author.labels
    # the val label is used by bluesky to check if a post should be viewable by people
    # who are not logged in. Only publicly available posts are crossposted.
    if labels and labels[0].val == "!no-unauthenticated":
        open = False
    url = "https://bsky.app/profile/" + user + "/post/" + uri.split("/")[-1]
    return user, cid, url, open

# Fetching video data
def get_video_data(post_data):
    did = post_data["post"]["author"]["did"]
    if hasattr(post_data.post.record.embed, "video"):
        blob_cid = post_data["post"]["record"]["embed"]["video"].ref.link
        alt = post_data["post"]["record"]["embed"]["alt"]
    else:
        blob_cid = post_data["post"]["record"]["embed"]["media"]["video"].ref.link
        alt = post_data["post"]["record"]["embed"]["media"]["alt"]
    url = "https://bsky.social/xrpc/com.atproto.sync.getBlob?did=%s&cid=%s" % (did, blob_cid)
    # Setting alt to empty string if it is noneType
    if not alt:
        alt = ""
    return {"url": url, "alt": alt}