"""
Gemini Conversation History Exporter
=====================================
Export all your Google Gemini conversations to individual JSON files.

How it works:
  Phase 1 - Scroll through the sidebar to discover all conversation URLs
  Phase 2 - Open each conversation and use the "AI Chat Exporter" Chrome
             extension to select all messages and export them as JSON

Prerequisites:
  - Chrome launched with --remote-debugging-port=9222
  - "AI Chat Exporter" Chrome extension installed
  - Logged into https://gemini.google.com/app
"""

import argparse
import asyncio
import os
import random
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

# ============== Default configuration ==============
GEMINI_APP_URL = "https://gemini.google.com/app"

# Sidebar scroll settings (higher = more thorough but slower)
SCROLL_STABLE_THRESHOLD = 12
SCROLL_WAIT = 1.5

# Plugin interaction timing
PLUGIN_SELECT_WAIT_MIN = 3.0
PLUGIN_SELECT_WAIT_MAX = 4.5
PLUGIN_SELECT_MAX_ROUNDS = 40
PLUGIN_SCROLL_STABLE_ROUNDS = 4
PLUGIN_EXPORT_WAIT_AFTER_CLICK = 1.5
PLUGIN_POPUP_DISMISS_WAIT = 0.8
PLUGIN_DOWNLOAD_POLL_SEC = 25

# Anti-rate-limit delay between conversations (seconds)
SLEEP_MIN, SLEEP_MAX = 3, 6
# ===================================================


def parse_args():
    parser = argparse.ArgumentParser(
        description="Export Google Gemini conversation history to JSON files.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python gemini_exporter.py
  python gemini_exporter.py --cdp-port 9223 --output-dir my_export
  python gemini_exporter.py --only-id abc123def456 --no-confirm
  python gemini_exporter.py --timeout 180 --no-skip
        """,
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=9222,
        help="Chrome DevTools Protocol port (default: 9222)",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="gemini_export",
        help="Directory to save exported JSON files (default: gemini_export)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Timeout in seconds per conversation (default: 120)",
    )
    parser.add_argument(
        "--no-confirm",
        action="store_true",
        help="Skip the confirmation prompt before starting",
    )
    parser.add_argument(
        "--only-id",
        type=str,
        default=None,
        help="Only export the conversation with this ID, then stop",
    )
    parser.add_argument(
        "--no-skip",
        action="store_true",
        help="Re-export conversations even if JSON file already exists",
    )
    return parser.parse_args()


def _url_to_id(url: str) -> str:
    m = re.search(r"/app/([a-f0-9]+)", (url or "").rstrip("/"))
    return m.group(1) if m else "unknown"


async def _scroll_sidebar_by_js(page, delta: int = 400):
    """Scroll the sidebar container that holds /app/ links via JS."""
    return await page.evaluate(
        """(delta) => {
        const links = document.querySelectorAll('a[href^="/app/"]');
        if (!links.length) return false;
        let el = links[0];
        while (el && el !== document.body) {
            const style = window.getComputedStyle(el);
            const overflow = style.overflowY || style.overflow;
            const scrollable = overflow === 'auto' || overflow === 'scroll' || overflow === 'overlay';
            if (scrollable && el.scrollHeight > el.clientHeight) {
                el.scrollTop += delta;
                return true;
            }
            el = el.parentElement;
        }
        const main = document.querySelector('nav') || document.querySelector('[role="navigation"]') || document.documentElement;
        if (main && main.scrollHeight > main.clientHeight) {
            main.scrollTop += delta;
            return true;
        }
        window.scrollBy(0, delta);
        return true;
    }""",
        delta,
    )


async def discover_conversation_urls(page) -> list:
    """Scroll through the sidebar to collect all /app/ conversation URLs."""
    seen_count = 0
    stable_rounds = 0
    all_urls = []

    while stable_rounds < SCROLL_STABLE_THRESHOLD:
        count = await page.evaluate(
            """() => {
            const links = document.querySelectorAll('a[href^="/app/"]');
            const urls = new Set();
            links.forEach(a => { if (a.href) urls.add(a.href); });
            return urls.size;
        }"""
        )
        all_urls = await page.evaluate(
            """() => {
            const links = document.querySelectorAll('a[href^="/app/"]');
            const urls = [];
            links.forEach(a => { if (a.href && !urls.includes(a.href)) urls.push(a.href); });
            return urls;
        }"""
        )
        if count > seen_count:
            seen_count = count
            stable_rounds = 0
            print(f"   Links found: {count}")
        else:
            stable_rounds += 1
            print(
                f"   No new links ({count}), stable {stable_rounds}/{SCROLL_STABLE_THRESHOLD}"
            )

        try:
            scrolled = await _scroll_sidebar_by_js(page, 400)
            if not scrolled:
                box = await page.locator("a[href^='/app/']").first.bounding_box()
                if box:
                    await page.mouse.move(
                        box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                    )
                await page.mouse.wheel(0, 400)
        except Exception:
            await page.mouse.wheel(0, 400)
        await asyncio.sleep(SCROLL_WAIT)

    return list(dict.fromkeys(all_urls))


async def _wait_for_plugin_buttons(page, timeout_sec: float = 20):
    has_both = False
    step = 1.0
    elapsed = 0
    while elapsed < timeout_sec:
        has_both = await page.evaluate(
            """() => {
            const text = document.body ? document.body.innerText || '' : '';
            return (text.includes('SELECT') || text.includes('CANCEL')) && text.includes('EXPORT');
        }"""
        )
        if has_both:
            return True, True
        await asyncio.sleep(step)
        elapsed += step
    select_ok = await page.evaluate(
        "() => { const t = (document.body && document.body.innerText) || ''; return t.includes('SELECT') || t.includes('CANCEL'); }"
    )
    export_ok = await page.evaluate(
        "() => (document.body && document.body.innerText || '').includes('EXPORT')"
    )
    return select_ok, export_ok


LOCATOR_SELECT_OR_CANCEL = (
    ".MuiButtonGroup-groupedOutlinedSecondary.MuiButtonGroup-lastButton, "
    ".MuiButtonGroup-groupedOutlinedError.MuiButtonGroup-lastButton"
)


async def _open_select_dropdown_and_choose_all(page):
    try:
        await page.locator(LOCATOR_SELECT_OR_CANCEL).first.click(timeout=8000)
    except Exception:
        return False
    await asyncio.sleep(0.7)
    try:
        await page.get_by_role("button", name="All (default)").click(timeout=5000)
    except Exception:
        return False
    return True


async def _get_scroll_state(page):
    return await page.evaluate(
        """() => {
        const main = document.querySelector('main') || document.querySelector('[role="main"]');
        const el = main || document.documentElement;
        return { scrollTop: el.scrollTop || 0, scrollHeight: el.scrollHeight || 0 };
    }"""
    )


async def run_select_all_until_top(page):
    last_state = None
    stable_rounds = 0
    for round_num in range(PLUGIN_SELECT_MAX_ROUNDS):
        ok = await _open_select_dropdown_and_choose_all(page)
        if not ok and round_num == 0:
            print("      [!] SELECT / All (default) button not found")
        delay = random.uniform(PLUGIN_SELECT_WAIT_MIN, PLUGIN_SELECT_WAIT_MAX)
        await asyncio.sleep(delay)
        state = await _get_scroll_state(page)
        key = (state.get("scrollTop"), state.get("scrollHeight"))
        if last_state is not None and key == last_state:
            stable_rounds += 1
            if stable_rounds >= PLUGIN_SCROLL_STABLE_ROUNDS:
                print(f"      Reached top after {round_num + 1} rounds")
                return True
        else:
            stable_rounds = 0
        last_state = key
        if round_num > 0 and round_num % 5 == 0:
            print(f"      SELECT All round {round_num + 1}")
    print("      Max rounds reached, stopping")
    return True


async def _export_one_via_plugin(
    page, context, url: str, download_dir: Path, skip_existing: bool
) -> bool:
    """Open a conversation, select all messages via plugin, and export to JSON."""
    conv_id = _url_to_id(url)
    out_path = download_dir / f"{conv_id}.json"
    if skip_existing and out_path.exists():
        return True

    await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(4)

    select_ok, export_ok = await _wait_for_plugin_buttons(page)
    if not select_ok:
        print("      [x] Plugin SELECT/CANCEL button not detected")
        return False
    if not export_ok:
        print("      [!] Plugin EXPORT button not detected")

    await run_select_all_until_top(page)

    # Snapshot existing files before clicking Export
    before_files = set()
    before_mtimes = {}
    for f in download_dir.glob("*.json"):
        before_files.add(f)
        before_mtimes[f] = f.stat().st_mtime

    download_dir_abs = str(download_dir.resolve())
    try:
        cdp = await context.new_cdp_session(page)
        await cdp.send(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": download_dir_abs},
        )
    except Exception as e:
        print(f"      [!] CDP download dir: {e}")
    await asyncio.sleep(0.2)
    try:
        await page.get_by_role("button", name="Export").click(timeout=8000)
    except Exception as e:
        print(f"      [x] EXPORT click failed: {e}")
        await _dismiss_popup(page)
        return False

    await asyncio.sleep(PLUGIN_EXPORT_WAIT_AFTER_CLICK)
    start = time.time()
    found = None
    while (time.time() - start) < PLUGIN_DOWNLOAD_POLL_SEC:
        await asyncio.sleep(0.5)
        for f in download_dir.glob("*.json"):
            is_new = f not in before_files
            is_modified = (
                f in before_mtimes and f.stat().st_mtime > before_mtimes.get(f, 0)
            )
            if not is_new and not is_modified:
                continue
            try:
                if f.resolve() != out_path.resolve():
                    shutil.move(str(f), str(out_path))
                found = out_path
                break
            except Exception as e:
                print(f"      [!] Rename failed: {e}")
                found = f
                break
        if found:
            break
    if found:
        print(f"      [ok] {out_path.name}")
    else:
        print("      [x] No new JSON file detected")
    await asyncio.sleep(PLUGIN_POPUP_DISMISS_WAIT)
    await _dismiss_popup(page)
    return bool(found)


async def _dismiss_popup(page):
    try:
        await page.get_by_text("导出成功！").first.press("Escape", timeout=3000)
    except Exception:
        pass
    try:
        await page.keyboard.press("Escape")
    except Exception:
        pass


async def _recover_page_after_timeout(context, page, home_url: str, timeout_nav: float = 20):
    """
    After a timeout (e.g. Canvas page stuck), try to navigate away.
    If that also fails, open a new tab so subsequent exports can continue.
    """
    try:
        await asyncio.wait_for(
            page.goto(
                home_url,
                wait_until="domcontentloaded",
                timeout=int(timeout_nav * 0.75),
            ),
            timeout=timeout_nav,
        )
        print("      [~] Left stuck page, continuing with current tab")
        return page
    except Exception:
        pass
    try:
        new_page = await context.new_page()
        old_page = page
        try:
            await asyncio.wait_for(old_page.close(), timeout=3)
        except Exception:
            pass
        print("      [~] Opened new tab, continuing")
        return new_page
    except Exception as e:
        print(f"      [!] Could not recover tab: {e}")
        return page


async def main(args):
    from playwright.async_api import async_playwright

    cdp_url = f"http://localhost:{args.cdp_port}"
    output_dir = args.output_dir
    timeout_per_conv = args.timeout
    skip_existing = not args.no_skip
    only_id = args.only_id

    print("=" * 60)
    print("Gemini Conversation Exporter")
    print("  Sidebar collection + AI Chat Exporter plugin")
    print("=" * 60)

    if not args.no_confirm:
        print(
            f"\nPrerequisites:"
            f"\n  1. Chrome launched with --remote-debugging-port={args.cdp_port}"
            f"\n  2. AI Chat Exporter extension installed"
            f"\n  3. Logged into Gemini with sidebar expanded"
        )
        input("\nPress Enter to start...")

    os.makedirs(output_dir, exist_ok=True)
    download_dir = Path(output_dir)

    async with async_playwright() as p:
        browser = None
        try:
            print("\nConnecting to Chrome...")
            browser = await p.chromium.connect_over_cdp(cdp_url)
        except Exception as e:
            err = str(e).lower()
            if "econnrefused" in err or str(args.cdp_port) in err:
                print(
                    f"\n[x] Cannot connect to localhost:{args.cdp_port}."
                    f"\n    Start Chrome with: --remote-debugging-port={args.cdp_port}"
                )
            raise

        contexts = browser.contexts
        if not contexts:
            print("[x] No browser context found")
            return
        context = contexts[0]
        page = context.pages[0] if context.pages else await context.new_page()
        print("[ok] Connected\n")

        # ===== Phase 1: Discover conversations =====
        print(f"{'='*50}")
        print("Phase 1: Collecting conversation links from sidebar")
        print(f"{'='*50}")
        await page.goto(GEMINI_APP_URL, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3)
        urls = await discover_conversation_urls(page)
        print(f"\n[ok] Found {len(urls)} conversations")

        if not urls:
            print("[!] No conversations found. Make sure you are logged in and the sidebar is expanded.")
            return

        if only_id:
            urls = [u for u in urls if _url_to_id(u) == only_id]
            print(f"[*] Single-ID mode: processing {only_id}")

        # ===== Phase 2: Export each conversation =====
        print(f"\n{'='*50}")
        print("Phase 2: Exporting conversations via plugin")
        print(f"{'='*50}")
        ok_count = 0
        failed_list = []
        for i, url in enumerate(urls):
            conv_id = _url_to_id(url)
            out_path = download_dir / f"{conv_id}.json"
            if skip_existing and out_path.exists():
                print(f"\n[{i+1}/{len(urls)}] Already exists, skipping: {conv_id[:20]}...")
                ok_count += 1
                if only_id and conv_id == only_id:
                    break
                continue

            print(f"\n[{i+1}/{len(urls)}] {conv_id[:20]}...")
            success = False
            for attempt in range(2):
                try:
                    success = await asyncio.wait_for(
                        _export_one_via_plugin(
                            page, context, url, download_dir, skip_existing
                        ),
                        timeout=timeout_per_conv,
                    )
                    if success:
                        ok_count += 1
                    elif not out_path.exists():
                        failed_list.append((conv_id, url))
                    break
                except asyncio.TimeoutError:
                    print(f"   [!] Timeout ({timeout_per_conv}s), skipping")
                    failed_list.append((conv_id, url))
                    page = await _recover_page_after_timeout(
                        context, page, GEMINI_APP_URL
                    )
                    break
                except Exception as e:
                    err = str(e)
                    if attempt == 0 and (
                        "Execution context was destroyed" in err
                        or "navigation" in err.lower()
                    ):
                        print("   [!] Retrying...")
                        await asyncio.sleep(1)
                        continue
                    print(f"   [x] {e}")
                    if not out_path.exists():
                        failed_list.append((conv_id, url))
                    if "closed" in err.lower() or "destroyed" in err.lower():
                        try:
                            new_page = await context.new_page()
                            page = new_page
                            print("      [~] Switched to new tab")
                        except Exception:
                            pass
                    break

            while len(context.pages) > 1:
                try:
                    await context.pages[-1].close()
                except Exception:
                    break

            delay = random.uniform(SLEEP_MIN, SLEEP_MAX)
            print(f"   Waiting {delay:.1f}s...")
            await asyncio.sleep(delay)

            if only_id and conv_id == only_id:
                print(f"\n[*] Target {only_id} processed, stopping.")
                break

        print(f"\n{'='*50}")
        print(f"Done: {ok_count}/{len(urls)} exported to {download_dir}/")
        print(f"{'='*50}")
        if failed_list:
            report_name = (
                f"failed_export_links_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            )
            report_path = download_dir / report_name
            with open(report_path, "w", encoding="utf-8") as f:
                for conv_id, url in failed_list:
                    f.write(url + "\n")
            print(f"\n[!] {len(failed_list)} conversations failed (links below):")
            print("-" * 50)
            for conv_id, url in failed_list:
                print(url)
            print("-" * 50)
            print(f"Links saved to: {report_path}")
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
