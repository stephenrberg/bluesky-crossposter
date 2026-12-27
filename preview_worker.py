import argparse
import json
import os
import sys
import traceback
from pathlib import Path

os.environ["CROSSPOSTER_PREVIEW_WORKER"] = "1"
os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")

if __name__ == "__main__":
    try:
        from input.fetch import get_posts
        from main.bluesky_url import PreviewRequestError
        from main.preview import PreviewCollector
        from output.send import send_posts

        parser = argparse.ArgumentParser()
        parser.add_argument("count", nargs="?", type=int, default=5)
        parser.add_argument("--url")
        parser.add_argument("--platform", action="append")
        args = parser.parse_args()

        cached_cards = json.loads(sys.stdin.read() or "{}") if not sys.stdin.isatty() else {}
        collector = PreviewCollector(link_cards=cached_cards)
        if args.url is not None:
            queues = get_posts(preview=collector, url=args.url)
            if args.platform and "all" not in args.platform:
                queues = {service: posts for service, posts in queues.items() if service in args.platform}
        else:
            queues = get_posts(preview=collector, count=args.count)
        send_posts(queues, preview=collector)
        print("\n__PREVIEW_RESULT__" + json.dumps(collector.items))
    except PreviewRequestError as exc:
        print("\n__PREVIEW_ERROR__" + json.dumps({"status": exc.status_code, "detail": exc.detail}), file=sys.stderr)
        raise SystemExit(1) from exc
    except Exception as exc:
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        error = f"{type(exc).__name__} at {Path(frame.filename).name}:{frame.lineno}"
        print("\n__PREVIEW_ERROR__" + json.dumps(error), file=sys.stderr)
        raise SystemExit(1) from exc
