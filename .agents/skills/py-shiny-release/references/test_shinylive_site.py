"""Test all shinylive Python examples on a given site for console errors.

Before testing, it checks that the site runs the latest shinylive release: the
version in the site's `shinylive.js` banner must match the newest
`posit-dev/shinylive` GitHub release. Use `--expect-version` to check against a
different version, e.g. a local Phase 6 build of a release that isn't tagged yet.

Usage:
    python test_shinylive_site.py <base_url> [output_json] [--expect-version X.Y.Z]

Examples:
    python test_shinylive_site.py "https://posit-dev.github.io/shinylive/py/examples/"
    python test_shinylive_site.py "https://shinylive.io/py/examples/"
    python test_shinylive_site.py "http://localhost:3000/examples/" --expect-version 0.12.0
"""

import argparse
import asyncio
import json
import re
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urljoin

from playwright.async_api import async_playwright

CACHE_BUSTER = str(int(time.time()))
MIN_EXAMPLES = 25


def fetch_examples() -> list[str]:
    """Dynamically fetch the list of Python examples from the shinylive repo.

    `examples/index.json` is the source of truth: it drives which apps get built
    into `examples.json`, and that is the only example content the site serves.
    Listing `examples/python/` instead over-counts, because unindexed app
    directories can linger on disk without ever being built or served.
    """
    result = subprocess.run(
        [
            "gh",
            "api",
            "repos/posit-dev/shinylive/contents/examples/index.json",
            "--jq",
            '.content | @base64d | fromjson | .[] | select(.engine == "python")'
            " | .examples[].apps[]",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    examples = sorted(
        line.strip() for line in result.stdout.strip().splitlines() if line.strip()
    )
    assert len(examples) >= MIN_EXAMPLES, (
        f"Expected at least {MIN_EXAMPLES} examples, but found {len(examples)}. "
        f"Check the shinylive repo for issues."
    )
    return examples


def latest_shinylive_release() -> str:
    """Return the newest `posit-dev/shinylive` release version, without a leading `v`."""
    result = subprocess.run(
        [
            "gh",
            "api",
            "repos/posit-dev/shinylive/releases/latest",
            "--jq",
            ".tag_name",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip().removeprefix("v")


def site_shinylive_version(base_url: str) -> str:
    """Read the shinylive version from the site's `shinylive.js` banner.

    The build writes `// Shinylive X.Y.Z` as the first line of `shinylive.js`. The
    examples page loads it from `../shinylive/shinylive.js`, which holds for both
    the deployed layout (`/py/examples/`) and `make serve` (`/examples/`).

    Raises `ValueError` if the banner is missing.
    """
    js_url = urljoin(base_url, f"../shinylive/shinylive.js?v={CACHE_BUSTER}")
    with urllib.request.urlopen(js_url, timeout=30) as resp:
        head = resp.read(200).decode("utf-8", errors="replace")
    match = re.match(r"// Shinylive (\S+)", head)
    if match is None:
        raise ValueError(f"No `// Shinylive X.Y.Z` banner at the top of {js_url}")
    return match.group(1)


async def test_example(browser, base_url, example_name, timeout_ms=45000):
    """Test a single shinylive example in a fresh context (no cache)."""
    # Fresh browser context = no cached data
    context = await browser.new_context()
    page = await context.new_page()
    errors = []

    def on_console(msg):
        if msg.type == "error":
            text = msg.text
            if any(
                skip in text
                for skip in [
                    "favicon.ico",
                    "Failed to load resource",
                    "net::ERR_",
                    "ResizeObserver",
                ]
            ):
                return
            errors.append(text)

    page.on("console", on_console)

    # Cache-busting query param
    url = f"{base_url}?v={CACHE_BUSTER}#{example_name}"
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        await asyncio.sleep(20)

        try:
            frame_locator = page.frame_locator("iframe")
            body_text = await frame_locator.locator("body").inner_text(timeout=5000)
            if "Traceback (most recent call last)" in body_text:
                errors.append(f"Python traceback in output: {body_text[:300]}")
        except Exception:
            pass

    except Exception as e:
        errors.append(f"Navigation error: {e}")
    finally:
        await page.close()
        await context.close()

    status = "ERROR" if errors else "OK"
    return example_name, status, errors


async def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("base_url")
    parser.add_argument("output_json", nargs="?")
    parser.add_argument(
        "--expect-version",
        help="Shinylive version the site must run (default: latest GitHub release)",
    )
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/") + "/"
    output_path = args.output_json

    expected = args.expect_version or latest_shinylive_release()
    actual = site_shinylive_version(base_url)
    print(f"Shinylive version on site: {actual} (expected {expected})")
    if actual != expected:
        print(
            f"\nERROR: {base_url} runs shinylive {actual}, not {expected}. "
            "Wait for the site to deploy the expected release, or pass "
            "--expect-version if a different version is intended."
        )
        return 1

    print("Fetching example list from GitHub...", flush=True)
    examples = fetch_examples()

    print(f"Testing site: {base_url}")
    print(f"Cache buster: ?v={CACHE_BUSTER}")
    print(f"Examples: {len(examples)}\n")

    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)

        batch_size = 5
        for i in range(0, len(examples), batch_size):
            batch = examples[i : i + batch_size]
            print(
                f"Testing batch {i // batch_size + 1}: {', '.join(batch)}...",
                flush=True,
            )
            tasks = [test_example(browser, base_url, name) for name in batch]
            batch_results = await asyncio.gather(*tasks)
            results.extend(batch_results)

        await browser.close()

    output = []
    for name, status, errors in results:
        output.append(
            {
                "example": name,
                "url": f"{base_url}#{name}",
                "status": status,
                "errors": errors,
            }
        )

    if output_path:
        with open(output_path, "w") as f:
            json.dump(output, f, indent=2)

    ok = sum(1 for r in results if r[1] == "OK")
    err = sum(1 for r in results if r[1] == "ERROR")
    print(f"\n{'=' * 60}")
    print(f"Site: {base_url}")
    print(f"Results: {ok} passed, {err} errors out of {len(results)} examples")
    print(f"{'=' * 60}")

    if err > 0:
        print("\nFailed examples:")
        for name, status, errors in results:
            if status == "ERROR":
                print(f"\n  {name}: {base_url}#{name}")
                for e in errors:
                    print(f"    - {e[:200]}")

    return 1 if err > 0 else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
