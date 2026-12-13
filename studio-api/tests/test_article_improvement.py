import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update

import app
import article_improvement as improvement
import article_library
import architecture_formats as formats
import diagram_rendering as diagrams
import store
import workflow
from agents import visual_content_agent as visuals
from article_state import ArticleStateManager


@pytest.fixture
def client(tmp_path,monkeypatch):
    engine=create_engine(f"sqlite:///{tmp_path/'improvement.db'}")
    monkeypatch.setattr(store,"engine",engine)
    monkeypatch.setattr(app,"redis",None)
    monkeypatch.setattr(app,"enqueue",lambda task,local,*args:local(*args))
    with TestClient(app.app,headers={"X-Studio-Key":app.TOKEN}) as client:
        yield client
    engine.dispose()


def draft(client,body):
    job=client.post('/v1/jobs/draft',json={"domain":"AI","topic":"Reliable systems"}).json()['id']
    path='/v1/jobs/'+job
    assert client.put(path+'/article',json={"revision":0,"title":"Reliable systems","body":body}).is_success
    return job,path


def model(prompt,**kwargs):
    label=next((label for prefix,label in [('Plan a scoped technical','Copilot edit plan'),('Edit this paragraph','Copilot revision'),('Audit the proposed technical','Copilot fact and citation check'),('Audit this proposed diagram','Diagram fact check'),('Inspect this diagram','Diagram analysis'),('Review this article excerpt','Editorial review of proposed revision')] if prompt.startswith(prefix)),kwargs.get('label'))
    if label=='Copilot edit plan':
        import re
        return {"paragraphs":list(dict.fromkeys(re.findall(r'paragraph:\d+',prompt)))}
    if label=='Copilot revision':
        original=prompt.split('Original paragraph:\n')[-1]
        return {"markdown":original.replace('The service stores the event with the order.','**Store the event with the order.**')}
    if label in {'Copilot fact and citation check','Diagram fact check'}: return {"safe":True}
    if label=='Diagram analysis': return {"action":"layout","issues":["poor_layout"]}
    if label=='Editorial review of proposed revision':
        return {"scores":{k:85 for k in workflow.reader_experience.QUALITY_DIMENSIONS}}
    raise AssertionError(label)


def start(client,path,**kwargs):
    response=client.post(path+'/improve',json={"revision":1,**kwargs})
    assert response.status_code==202,response.text
    return client.get(path+'/improve').json()


def test_quick_preview_selected_apply_and_versions(client,monkeypatch):
    monkeypatch.setattr(workflow,'chat',model)
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.\n\n## Retry design\n\nThe service stores the event with the order.')
    original=client.get(path).json()['result']['article']
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='ready' and len(proposal['changes'])==2
    assert proposal['findings'] and proposal['plan'] and proposal['outcome']=='SUCCESS'
    assert client.get(path).json()['result']['article']==original
    first=proposal['changes'][0]['id']
    assert client.put(path+'/improve',json={"revision":0,"attempt":proposal['attempt']}).status_code==409
    assert client.put(path+'/improve',json={"revision":1,"attempt":proposal['attempt'],"selected":[first]}).is_success
    current=client.get(path).json()['result']
    assert current['article'].count('**Store')==1 and current['revision']==2
    assert current['article'].count('The service stores')==1
    assert client.get(path+'/versions/1').json()['article']==original
    assert not current['review'].get('publication_review')
    assert not current['review']['reader_experience']['scores'].get('humanization')


def test_unchanged_is_not_success_and_reject_preserves_original(client,monkeypatch):
    def unchanged(prompt,**kwargs):
        if prompt.startswith('Edit this paragraph'): return {"markdown":prompt.split('Original paragraph:\n')[-1]}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',unchanged)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='no_changes' and proposal['outcome']=='NO_CHANGES' and not proposal['changes']
    assert client.put(path+'/improve',json={"revision":1,"attempt":proposal['attempt']}).status_code==409
    assert client.put(path+'/improve',json={"revision":1,"attempt":proposal['attempt'],"reject":True}).is_success
    assert client.get(path+'/improve').json()['status']=='rejected'
    assert client.get(path).json()['result']['revision']==1


@pytest.mark.parametrize('fmt',['mermaid','drawio'])
def test_visual_preview_preserves_editable_diagram_versions(client,monkeypatch,fmt):
    monkeypatch.setattr(workflow,'chat',model)
    job,path=draft(client,'## System architecture\n\nClient calls API.')
    graph=formats.prepare({"nodes":[{"id":"a","label":"Client","x":0,"y":0},{"id":"b","label":"API","x":700,"y":0}],
                           "edges":[{"from":"a","to":"b"}]},fmt,'System architecture')
    asset=diagrams._persist(app.TENANT,job,graph)
    item=store.get_job(app.TENANT,job)
    original=item['result']['article']+'\n\n'+diagrams._markdown_image(asset)
    with store.engine.begin() as conn:
        conn.execute(update(store.jobs).where(store.jobs.c.id==job).values(result={**item['result'],'article':original,'diagram_report':[]}))
    proposal=start(client,path,mode='visual')
    assert proposal['status']=='ready',proposal
    new=proposal['diagrams'][0]
    assert new['id']!=asset['id']
    row=diagrams.lookup(new['id'],app.TENANT)
    source=json.loads(row['source'])
    assert source['diagram_format']==fmt and formats.decode(source['diagram_source'],fmt)['edges']
    assert row['svg'].startswith(b'<svg') and row['png'].startswith(b'\x89PNG')
    assert 'diagram_source' not in json.dumps(proposal)
    assert client.put(path+'/improve',json={"revision":1,"attempt":proposal['attempt']}).is_success
    assert diagrams.lookup(asset['id'],app.TENANT)
    assert asset['id'] in client.get(path+'/versions/1').json()['article']


def test_invalid_diagram_does_not_replace_original(client,monkeypatch):
    monkeypatch.setattr(workflow,'chat',model)
    monkeypatch.setattr(workflow,'diagram_agent',lambda _: {'nodes':[],'edges':[]})
    _,path=draft(client,'## RAG workflow\n\nClient calls API.')
    original=client.get(path).json()['result']['article']
    proposal=start(client,path,mode='visual')
    assert proposal['status']=='failed' and proposal['failures']
    assert client.get(path).json()['result']['article']==original
    assert not proposal['changed_blocks']


def test_partial_failure_resume_keeps_completed_sections(client,monkeypatch):
    calls=[]
    def flaky(prompt,**kwargs):
        if prompt.startswith('Edit this paragraph'):
            calls.append(prompt)
            if 'Retry marker' in prompt: raise httpx.ConnectError('offline')
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',flaky)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.\n\n## Retry design\n\nThe service stores the event with the order. Retry marker remains.')
    proposal=start(client,path,mode='quick')
    assert proposal['outcome']=='PARTIAL' and len(proposal['changes'])==1
    first_calls=sum('Retry marker' not in c for c in calls)
    def recovered(prompt,**kwargs):
        if prompt.startswith('Edit this paragraph'): calls.append(prompt)
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',recovered)
    resumed=start(client,path,resume=proposal['attempt'])
    assert resumed['outcome']=='SUCCESS' and len(resumed['changes'])==2
    assert sum('Retry marker' not in c for c in calls)==first_calls


def test_copilot_broad_requests_share_engine_and_settings(client,monkeypatch):
    monkeypatch.setattr(workflow,'chat',model)
    policy=improvement.ImprovementSettings(default_mode='quick',images=False).model_dump()
    assert client.put('/v1/admin/improvement-settings',json=policy).is_success
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    assert client.get(path+'/improve').json()['default_mode']=='quick'
    proposal=start(client,path,instruction='Improve everything.')
    assert proposal['plan'] and proposal['settings']==policy
    assert proposal['status']=='ready'


def test_apply_rejects_missing_asset_transactionally(client,monkeypatch):
    monkeypatch.setattr(workflow,'chat',model)
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    item=store.get_job(app.TENANT,job); result=item['result']
    pending=result['reader_improvement']
    pending['changes'][0]['after']+='\n![Missing](/api/studio/diagrams/00000000-0000-4000-8000-000000000001/svg)\n'
    with store.engine.begin() as conn:
        conn.execute(update(store.jobs).where(store.jobs.c.id==job).values(result={**result,'reader_improvement':pending}))
    response=client.put(path+'/improve',json={"revision":1,"attempt":proposal['attempt']})
    assert response.status_code==409
    assert client.get(path).json()['result']['revision']==1
    assert client.get(path+'/versions').json()['current']==1


def test_good_sections_are_not_rewritten(client,monkeypatch):
    def unexpected(*args,**kwargs): raise AssertionError('No model work should be required')
    monkeypatch.setattr(workflow,'chat',unexpected)
    _,path=draft(client,'## Delivery design\n\n**Keep the transaction atomic.**\n\n- Record the order.\n- Record the event.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='no_changes' and not proposal['plan']


def test_quality_regression_rejects_revision(client,monkeypatch):
    def degraded(prompt,**kwargs):
        if prompt.startswith('Review this article excerpt'):
            return {'scores':{k:40 if '**Store' in prompt else 90 for k in workflow.reader_experience.QUALITY_DIMENSIONS}}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',degraded)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='failed' and 'regression' in proposal['notice']
    assert client.get(path).json()['result']['revision']==1


def test_image_replacement_preserves_previous_asset(client,monkeypatch):
    def image_model(prompt,**kwargs):
        if prompt.startswith('Inspect an article image'): return {'action':'regenerate','issues':['unrelated_caption']}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',image_model)
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    item=store.get_job(app.TENANT,job)
    state={'tenant':app.TENANT,'job_id':job,'spec':item['input'],'synthesis':{},'manager':ArticleStateManager(app.TENANT,job)}
    storyboard=visuals.VisualStoryboardAgent(state,{'title':'Reliable systems','executive_summary':''},[],{})
    old=storyboard.generate_briefs([storyboard.prompts.brief('technical_illustration','Unrelated image','A different topic.',section='Delivery design')],namespace='fixture')[0]
    with store.engine.begin() as conn:
        conn.execute(update(store.jobs).where(store.jobs.c.id==job).values(result={**item['result'],
            'article':item['result']['article']+'\n\n'+visuals.markdown_image(old),'media_assets':[old]}))
    proposal=start(client,path,mode='visual')
    assert proposal['status']=='ready' and len(proposal['media_assets'])==1
    new=proposal['media_assets'][0]
    assert new['asset_id']!=old['asset_id'] and new['alt_text']
    assert client.put(path+'/improve',json={'revision':1,'attempt':proposal['attempt']}).is_success
    assert visuals.lookup(old['asset_id'],app.TENANT) and visuals.lookup(new['asset_id'],app.TENANT)
    assert old['asset_id'] in client.get(path+'/versions/1').json()['article']


def test_practical_mode_validates_code_and_preserves_article(client,monkeypatch):
    def lab_model(prompt,**kwargs):
        if prompt.startswith('Plan a small practical lab'): return {'files':[{'path':'README.md','language':'text'},{'path':'main.py','language':'python'}]}
        if prompt.startswith('Generate this one canonical lab file'):
            return {'content':'print("hello")' if '"path": "main.py"' in prompt else 'NOT EXECUTION-VERIFIED. Run python main.py. Expected output: hello. Troubleshooting: check Python is installed.'}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',lab_model)
    _,path=draft(client,'## Implementation guide\n\nUse Python to print a greeting.')
    proposal=start(client,path,mode='practical')
    assert proposal['status']=='ready',proposal
    assert 'filename=main.py' in proposal['article'] and 'NOT EXECUTION-VERIFIED' in proposal['article']
    assert 'print("hello")' in proposal['article']


def test_reject_running_job_prevents_late_save(client,monkeypatch):
    monkeypatch.setattr(app,'enqueue',lambda *args:None)
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert client.put(path+'/improve',json={'revision':1,'attempt':proposal['attempt'],'reject':True}).is_success
    assert not workflow.save_improvement(app.TENANT,job,1,proposal['attempt'],{'status':'ready','article':'late result'})
    assert client.get(path+'/improve').json()['status']=='rejected'


def test_restart_recovers_preview_checkpoints(client,monkeypatch):
    monkeypatch.setattr(app,'enqueue',lambda *args:None)
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert workflow.save_improvement(app.TENANT,job,1,proposal['attempt'],{'checkpoints':{'section:2':{'status':'completed'}}})
    improvement.recover_local()
    recovered=store.get_job(app.TENANT,job)['result']['reader_improvement']
    assert recovered['status']=='failed' and recovered['checkpoints']['section:2']['status']=='completed'
    assert 'Resume' in recovered['notice']


@pytest.mark.parametrize('bad',[{}, {'markdown':''}, None])
def test_empty_or_malformed_edit_is_failure_not_no_changes(client,monkeypatch,bad):
    def empty(prompt,**kwargs):
        if prompt.startswith('Edit this paragraph'): return bad
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',empty)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='failed' and proposal['outcome']=='FAILED'
    assert proposal['failures'] and client.get(path).json()['result']['revision']==1


def test_foreign_asset_cannot_enter_revision(client):
    job,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    graph=formats.prepare({'nodes':[{'id':'a','label':'Client'},{'id':'b','label':'API'}],'edges':[{'from':'a','to':'b'}]},'mermaid','Client')
    asset=diagrams._persist('another-workspace',job,graph)
    with pytest.raises(ValueError,match='unavailable'):
        improvement.validate_assets(diagrams._markdown_image(asset),app.TENANT,job)


def test_heading_changes_update_contents_and_remain_atomic(client,monkeypatch):
    def heading_model(prompt,**kwargs):
        if prompt.startswith('Replace this vague section'): return {'title':'Event order'}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',heading_model)
    _,path=draft(client,'## Contents\n\n- [Overview](#overview)\n\n## Overview\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='ready',proposal
    assert '[Event order](#event-order)' in proposal['article']
    assert proposal['changes'][0]['id']=='article'
    assert client.put(path+'/improve',json={'revision':1,'attempt':proposal['attempt']}).is_success


def test_regenerate_repeats_only_selected_section(client,monkeypatch):
    calls=[]
    def counted(prompt,**kwargs):
        if prompt.startswith('Edit this paragraph'): calls.append(prompt)
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',counted)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.\n\n## Retry design\n\nThe service stores the event with the order. Retry marker remains.')
    proposal=start(client,path,mode='quick')
    calls.clear()
    regenerated=start(client,path,resume=proposal['attempt'],regenerate=[proposal['changes'][0]['id']])
    assert regenerated['status']=='ready' and len(regenerated['changes'])==2
    assert len(calls)==1 and 'Retry marker' not in calls[0]


def test_incomplete_quality_review_is_explicit_partial_result(client,monkeypatch):
    def no_scores(prompt,**kwargs):
        if prompt.startswith('Review this article excerpt'): return {}
        return model(prompt,**kwargs)
    monkeypatch.setattr(workflow,'chat',no_scores)
    _,path=draft(client,'## Delivery design\n\nThe service stores the event with the order.')
    proposal=start(client,path,mode='quick')
    assert proposal['status']=='ready' and proposal['outcome']=='PARTIAL'
    assert proposal['failures'][0]['action']=='quality_review'


def test_opening_visuals_are_included_and_diagram_only_request_keeps_images(client,monkeypatch):
    monkeypatch.setattr(workflow,'chat',model)
    job,path=draft(client,'Opening explanation.\n\n## Delivery design\n\nClient calls API.')
    graph=formats.prepare({'nodes':[{'id':'a','label':'Client'},{'id':'b','label':'API'}],'edges':[{'from':'a','to':'b'}]},'mermaid','Delivery design')
    asset=diagrams._persist(app.TENANT,job,graph)
    item=store.get_job(app.TENANT,job)
    with store.engine.begin() as conn:
        conn.execute(update(store.jobs).where(store.jobs.c.id==job).values(result={**item['result'],
            'article':item['result']['article'].replace('Opening explanation.', 'Opening explanation.\n\n'+diagrams._markdown_image(asset))}))
    proposal=start(client,path,instruction='Improve all diagrams')
    assert proposal['status']=='ready' and proposal['changes'][0]['id']=='opening'
    assert proposal['plan'][0]['action']=='diagram'
    item=store.get_job(app.TENANT,job)
    engine=improvement.ArticleImprovementOrchestrator(app.TENANT,job,item,None,None,None)
    assert engine.policy['diagrams'] and not engine.policy['images']
