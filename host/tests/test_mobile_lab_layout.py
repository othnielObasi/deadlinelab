"""A narrow lab must fit the viewport while its data tables remain accessible."""
import os
from pathlib import Path
import shutil
import threading

import pytest

playwright = pytest.importorskip('playwright.sync_api')
from dlab.serve import make_server


def test_mobile_lab_has_no_document_overflow_and_tables_remain_scrollable():
    root = Path(os.environ.get('DLAB_SOURCE_ROOT', Path(__file__).resolve().parents[2]))
    dashboard = Path(os.environ.get('DLAB_DASHBOARD', root / 'dashboard' / 'index.html'))
    evidence = root / 'evidence'
    if not (evidence / 'results-fixed.jsonl').is_file():
        pytest.skip('committed QNX evidence is not available')
    candidates = [shutil.which(x) for x in ('chromium', 'chromium-browser', 'google-chrome', 'chrome')]
    candidates += [r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                   r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe']
    executable = next((p for p in candidates if p and Path(p).is_file()), None)
    if not executable:
        pytest.skip('a system Chromium browser is required')
    server = make_server(evidence, '127.0.0.1', 0, dashboard)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch(executable_path=executable, headless=True)
            try:
                for theme in ('light', 'dark'):
                    for width in (320, 375, 390, 1280):
                        page = browser.new_page(viewport={'width': width, 'height': 812})
                        page.add_init_script(f"localStorage.setItem('dlab-theme', '{theme}')")
                        errors = []
                        page.on('pageerror', lambda error: errors.append(str(error)))
                        page.goto(f'http://127.0.0.1:{server.server_address[1]}/#lab?run=fixed&compare=inherit', wait_until='load')
                        page.locator('#tail-chart svg').wait_for(timeout=30000)
                        assert page.locator('#compare-panel table').count() == 1
                        assert page.evaluate('document.documentElement.scrollWidth') <= width, (theme, width, 'closed')
                        page.locator('#tail-chart details summary').click()
                        assert page.evaluate('document.documentElement.scrollWidth') <= width, (theme, width, 'open')
                        regions = page.locator('#tail-chart details [role="region"]')
                        assert regions.count() == 2
                        assert regions.first.get_attribute('tabindex') == '0'
                        assert regions.first.locator('tr').count() > 2
                        compare = page.locator('#compare-panel [role="region"]')
                        assert compare.count() == 1 and compare.get_attribute('tabindex') == '0'
                        page.locator('#view-lab details').evaluate_all('(details) => details.forEach((item) => { item.open = true; })')
                        assert page.evaluate('document.documentElement.scrollWidth') <= width, (theme, width, 'all lab sections open')
                        assert not errors, errors
                        page.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
