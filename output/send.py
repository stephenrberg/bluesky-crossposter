import os
from settings import settings
from output import twitter, mastodon, bluesky, meta, tumblr
from main.db import database

# Function for processing post queue
def send_posts(queues, preview=None):
    if os.environ.get("CROSSPOSTER_PREVIEW_WORKER") == "1" and preview is None:
        raise RuntimeError("Preview workers cannot dispatch without a collector")
    # Running through and posting to each included service
    for service in queues:
        if not queues[service]:
            continue
        if service == "bluesky":
            bluesky.output(queues[service], preview=preview)
        elif service == "mastodon":
            mastodon.output(queues[service], preview=preview)
        elif service == "twitter":
            twitter.output(queues[service], preview=preview)
        # Add the new Meta services here
        elif service == "instagram":
            meta.output("instagram", queues[service], preview=preview)
        elif service == "threads":
            meta.output("threads", queues[service], preview=preview)
        elif service == "tumblr":
            tumblr.output(queues[service], preview=preview)

    if preview is not None:
        return
    # Running through and deleting deleted posts
    for id in database.deleted:
        if settings.outputs["twitter"] and settings.input_source != "twitter" and database.get_id(id, "twitter"):
            twitter.delete_post(id)
        if settings.outputs["mastodon"] and settings.input_source != "mastodon" and database.get_id(id, "mastodon"):
            mastodon.delete_post(id)
        if settings.outputs["bluesky"] and settings.input_source != "bluesky" and database.get_id(id, "bluesky"):
            bluesky.delete_post(id)
        # Note: Threads and Instagram APIs generally don't support deleting via API for 3rd party apps yet
        if settings.outputs["tumblr"] and settings.input_source != "tumblr" and database.get_id(id, "tumblr"):
            tumblr.delete_post(id)
        database.remove(id)