import json
import time
import urllib.error
import urllib.request

# redirects are refused, otherwise urllib would carry the key header to whatever host it gets sent to

RETRY_CODES = (429, 500, 502, 503, 504)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirects are not followed", headers, fp)


OPENER = urllib.request.build_opener(NoRedirect)


def read_json(request, tries=3):
    for attempt in range(tries):
        try:
            with OPENER.open(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            if err.code in RETRY_CODES and attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
        except urllib.error.URLError:
            if attempt < tries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
