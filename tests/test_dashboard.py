import json
from app.config import load_settings
from app.dashboard_layout import DashboardLayout


def test_layout_saves_live_without_changing_controls_or_credentials(client,headers,monkeypatch):
    monitor=client.app.state.monitor
    monitor.running=True;monitor.armed=True;monitor.settings.printer.access_code='KEEPCODE'
    monitor.settings.power_recovery.enabled=True
    monkeypatch.setattr(monitor.printer,'command',lambda *a,**k:(_ for _ in ()).throw(AssertionError('Layout changes must not control the printer')))
    layout=client.get('/api/dashboard/layout').json()
    layout['cards'].reverse();layout['cards'][0].update(title='My activity',height=420,span=12,visible=False)
    layout.update(density='compact',canvas='contained')
    assert client.put('/api/dashboard/layout',json=layout).status_code==403
    response=client.put('/api/dashboard/layout',headers=headers,json=layout)
    assert response.status_code==200 and response.json()==layout
    assert monitor.running and monitor.armed and monitor.settings.power_recovery.enabled
    assert monitor.settings.printer.access_code=='KEEPCODE'
    assert load_settings().dashboard.model_dump()==layout
    assert client.get('/api/state').json()['settings']['dashboard']==layout
    assert 'access_code' not in response.text
    monitor.running=False;monitor.armed=False


def test_invalid_layout_does_not_replace_saved_one(client,headers):
    original=client.get('/api/dashboard/layout').json()
    for change in ['unknown','duplicate','size','secret','multiline']:
        value=json.loads(json.dumps(original))
        if change=='unknown':value['cards'][0]['id']='unknown'
        elif change=='duplicate':value['cards'].append(value['cards'][0])
        elif change=='size':value['cards'][0]['span']=1
        elif change=='secret':value['api_key']='forbidden'
        else:value['cards'][0]['title']='bad\ntitle'
        assert client.put('/api/dashboard/layout',headers=headers,json=value).status_code==422
        assert client.get('/api/dashboard/layout').json()==original


def test_future_cards_are_added_without_resetting_existing_preferences():
    layout=DashboardLayout.model_validate({'cards':[{'id':'camera','span':12,'height':None,'visible':False,'title':'My camera'}]})
    assert layout.cards[0].id=='camera' and not layout.cards[0].visible
    assert len(layout.cards)==14 and len({card.id for card in layout.cards})==14


def test_each_dashboard_slot_has_one_panel_and_a_unique_id(client):
    from html.parser import HTMLParser
    class Page(HTMLParser):
        def __init__(self):super().__init__();self.ids=[];self.current=None;self.panels={}
        def handle_starttag(self,tag,attrs):
            values=dict(attrs)
            if values.get('id'):self.ids.append(values['id'])
            if 'dashboard-widget' in values.get('class','').split():self.current=values['data-widget'];self.panels[self.current]=0
            if tag=='article' and self.current:self.panels[self.current]+=1
        def handle_endtag(self,tag):
            if tag=='article':self.current=None
    page=Page();page.feed(client.get('/').text)
    assert len(page.ids)==len(set(page.ids))
    assert len(page.panels)==14 and all(number==1 for number in page.panels.values())
