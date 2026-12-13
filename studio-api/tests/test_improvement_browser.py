"""Browser regression against a built frontend and an isolated in-process API.

Opt in with STUDIO_TEST_WEB_URL=http://localhost:3001. Requires Playwright and
installed Chrome (or set STUDIO_TEST_BROWSER to another Playwright channel).
"""
import os
from urllib.parse import urlsplit

import pytest

from test_article_improvement import client, draft, model
import app
import workflow
import store
import architecture_formats as formats
import diagram_rendering as diagrams
from sqlalchemy import update


@pytest.fixture
def browser_page(client,monkeypatch):
    origin=os.getenv('STUDIO_TEST_WEB_URL')
    if not origin: pytest.skip('STUDIO_TEST_WEB_URL is not configured')
    playwright=pytest.importorskip('playwright.sync_api')
    monkeypatch.setattr(workflow,'chat',model)
    with playwright.sync_playwright() as p:
        browser=p.chromium.launch(channel=os.getenv('STUDIO_TEST_BROWSER','chrome'),headless=True)
        page=browser.new_page(viewport={"width":1500,"height":1000})
        state={"fail_reads":False}
        def api(route):
            req=route.request
            url=urlsplit(req.url)
            path='/v1/'+url.path.split('/api/studio/',1)[1]
            if state["fail_reads"] and req.method=='GET' and path.startswith('/v1/jobs/') and path.count('/')==3:
                route.fulfill(status=503,content_type='application/json',body='{"detail":"Temporary read outage"}')
                return
            response=client.request(req.method,path+('?' + url.query if url.query else ''),content=req.post_data_buffer,
                                    headers={"Content-Type":req.headers.get('content-type','application/json')})
            route.fulfill(status=response.status_code,body=response.content,
                          headers={"content-type":response.headers.get('content-type','application/json')})
        page.route('**/api/studio/**',api)
        yield page,origin,state
        browser.close()


def test_button_preview_selected_apply_and_refresh(client,browser_page,tmp_path):
    from playwright.sync_api import expect
    page,origin,_=browser_page
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.\n\n## Retry design\n\nThe service stores the event with the order.')
    page.goto(origin+'/?article='+job)
    page.get_by_role('button',name='Improve Article',exact=True).click()
    dialog=page.get_by_role('dialog',name='Improve Article',exact=True)
    expect(dialog.get_by_label('Improvement mode')).to_have_value('complete')
    dialog.get_by_label('Improvement mode').select_option('quick')
    with page.expect_request(lambda r:r.url.endswith('/improve') and r.method=='POST') as requested:
        dialog.get_by_role('button',name='Generate preview',exact=True).click()
    assert requested.value.post_data_json['mode']=='quick'
    expect(dialog.get_by_role('button',name='Accept all changes')).to_be_visible(timeout=30000)
    expect(dialog.locator('.improvement-change')).to_have_count(2)
    expect(dialog.locator('strong').filter(has_text='Store the event with the order.')).to_have_count(2)
    dialog.get_by_label('Retry design',exact=True).uncheck()
    page.screenshot(path=str(tmp_path/'improvement-preview.png'),full_page=True)
    dialog.get_by_role('button',name='Accept selected changes').click()
    expect(dialog).not_to_be_visible(timeout=15000)
    expect(page.locator('article strong').filter(has_text='Store the event with the order.')).to_have_count(1)
    saved=client.get(path).json()['result']
    assert saved['revision']==2 and saved['article'].count('**Store')==1
    page.reload()
    expect(page.locator('article strong').filter(has_text='Store the event with the order.')).to_have_count(1)
    page.screenshot(path=str(tmp_path/'improvement-applied.png'),full_page=True)


def test_diagram_before_after_images_render(client,browser_page,tmp_path):
    from playwright.sync_api import expect
    page,origin,_=browser_page
    job,path=draft(client,'## Azure architecture\n\nClient calls API.')
    graph=formats.prepare({"nodes":[{"id":"a","label":"Client","x":0,"y":0},{"id":"b","label":"API","x":700,"y":0}],
                           "edges":[{"from":"a","to":"b"}]},'drawio','Azure architecture')
    asset=diagrams._persist(app.TENANT,job,graph)
    item=store.get_job(app.TENANT,job)
    with store.engine.begin() as conn:
        conn.execute(update(store.jobs).where(store.jobs.c.id==job).values(result={**item['result'],
            'article':item['result']['article']+'\n\n'+diagrams._markdown_image(asset),'diagram_report':[]}))
    page.goto(origin+'/?article='+job)
    page.get_by_role('button',name='Improve Article',exact=True).click()
    dialog=page.get_by_role('dialog',name='Improve Article',exact=True)
    dialog.get_by_label('Improvement mode').select_option('visual')
    dialog.get_by_role('button',name='Generate preview',exact=True).click()
    expect(dialog.locator('.improvement-change')).to_have_count(1,timeout=30000)
    images=dialog.locator('.improvement-change img')
    expect(images).to_have_count(2)
    for image in images.all():
        image.scroll_into_view_if_needed()
        expect(image).to_be_visible()
        image.evaluate('(img) => img.decode()')
        assert image.evaluate('(img) => img.complete && img.naturalWidth > 0')
    page.screenshot(path=str(tmp_path/'diagram-before-after.png'),full_page=True)
    assert images.nth(0).get_attribute('src')!=images.nth(1).get_attribute('src')


def test_saved_revision_survives_frontend_refresh_failure(client,browser_page):
    from playwright.sync_api import expect
    page,origin,state=browser_page
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    page.goto(origin+'/?article='+job)
    page.get_by_role('button',name='Improve Article',exact=True).click()
    dialog=page.get_by_role('dialog',name='Improve Article',exact=True)
    dialog.get_by_label('Improvement mode').select_option('quick')
    dialog.get_by_role('button',name='Generate preview',exact=True).click()
    expect(dialog.get_by_role('button',name='Accept all changes')).to_be_visible(timeout=30000)
    state['fail_reads']=True
    dialog.get_by_role('button',name='Accept all changes').click()
    expect(dialog.get_by_role('button',name='Reload saved article')).to_be_visible(timeout=30000)
    assert client.get(path).json()['result']['revision']==2
    expect(dialog.get_by_role('button',name='Accept all changes')).to_be_disabled()
    state['fail_reads']=False
    dialog.get_by_role('button',name='Reload saved article').click()
    expect(dialog).not_to_be_visible(timeout=15000)
    expect(page.locator('article strong').filter(has_text='Store the event with the order.')).to_have_count(1)
