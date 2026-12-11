"""Recovery transport is exercised with fake sockets and no network access."""
from types import SimpleNamespace

import pytest
import paho.mqtt.client as mqtt

from app.recovery_transport import OneAttemptPublisher


ENDPOINT={'host':'private-printer','username':'private-user','password':'private-code','tls_context':object()}


@pytest.fixture
def transport(monkeypatch):
    clock=SimpleNamespace(now=0.)
    monkeypatch.setattr('app.recovery_transport.time',SimpleNamespace(monotonic=lambda:clock.now))
    clients=[];options={}
    class Socket:
        def __init__(self):self.closed=False;self.calls=[]
        def shutdown(self,how):self.calls.append('shutdown')
        def close(self):self.closed=True;self.calls.append('close')
    class Client:
        def __init__(self,*args,**kwargs):
            self.args=args;self.kwargs=kwargs;self.connection=Socket();self.calls=[]
            self.loop_count=0;self.connected_once=False;self.publication=None
            self.options=dict(options);clients.append(self)
        def username_pw_set(self,*args):pass
        def tls_set_context(self,context):assert context is ENDPOINT['tls_context']
        def connect(self,host,port,keepalive):
            self.calls.append('connect')
            if self.options.get('connect_error'):raise OSError('private-printer private-code')
            return mqtt.MQTT_ERR_SUCCESS
        def loop(self,timeout):
            assert 0<=timeout<=.1
            clock.now+=timeout;self.loop_count+=1
            if not self.connected_once and self.options.get('connack',True):
                self.connected_once=True
                self.on_connect(self,None,None,SimpleNamespace(is_failure=self.options.get('reject',False)),None)
            if self.publication is not None:
                if self.options.get('drop'):
                    self.on_disconnect(self,None,None,None,None)
                    return mqtt.MQTT_ERR_CONN_LOST
                if self.options.get('ack',True):self.publication.published=True
            return mqtt.MQTT_ERR_SUCCESS
        def publish(self,topic,payload,qos,retain):
            self.calls.append(('publish',topic,payload,qos,retain))
            if self.options.get('publish_error'):raise OSError('private-user private-code')
            info=SimpleNamespace(rc=self.options.get('publish_rc',mqtt.MQTT_ERR_SUCCESS),published=False)
            info.is_published=lambda:info.published
            self.publication=info;return info
        def socket(self):return self.connection
        def disconnect(self):
            assert self.connection.closed, 'Socket must close before disconnect can flush pending data'
            self.calls.append('disconnect')
        def loop_start(self):pytest.fail('Recovery must not start a background thread')
        def reconnect(self):pytest.fail('An old recovery command channel must never reconnect')
    monkeypatch.setattr('app.recovery_transport.mqtt.Client',Client)
    return SimpleNamespace(clock=clock,clients=clients,options=options)


def test_unique_no_reconnect_clients_and_exact_single_publication(transport):
    identifiers=[]
    for number in range(2):
        publisher=OneAttemptPublisher(ENDPOINT).open();client=transport.clients[-1]
        identifiers.append(client.kwargs['client_id'])
        assert client.kwargs['clean_session'] and not client.kwargs['reconnect_on_failure']
        assert client.kwargs['protocol']==mqtt.MQTTv311
        result=publisher.publish('device/TEST/request','{"print":{"command":"resume"}}')
        result.wait_for_publish(timeout=1)
        assert result.rc==0 and result.is_published()
        with pytest.raises(RuntimeError,match='Only one'):publisher.publish('device/TEST/request','second')
        assert [entry for entry in client.calls if isinstance(entry,tuple)]==[
            ('publish','device/TEST/request','{"print":{"command":"resume"}}',1,False)]
        publisher.close();publisher.close()
        assert client.connection.calls==['shutdown','close']
        assert client.calls.count('disconnect')==1 and publisher._client is None
        assert publisher._endpoint=={} and ENDPOINT['password']=='private-code'
        with pytest.raises(RuntimeError,match='cannot be reused'):publisher.open()
    assert len(set(identifiers))==2


@pytest.mark.parametrize('option',[{'connect_error':True},{'connack':False},{'reject':True}])
def test_connection_failures_close_without_queueing_a_resume(transport,option):
    transport.options.update(option);publisher=OneAttemptPublisher(ENDPOINT)
    with pytest.raises(RuntimeError) as error:publisher.open()
    assert 'No Resume was queued' in str(error.value)
    assert all(secret not in str(error.value) for secret in ['private-printer','private-user','private-code'])
    client=transport.clients[0]
    assert not any(isinstance(entry,tuple) for entry in client.calls)
    assert client.connection.closed and publisher._client is None
    assert transport.clock.now<=8.1


def test_missing_ack_times_out_without_republish_or_reconnect(transport):
    transport.options['ack']=False
    publisher=OneAttemptPublisher(ENDPOINT).open();client=transport.clients[0]
    result=publisher.publish('device/TEST/request','resume');start=transport.clock.now
    result.wait_for_publish(timeout=3)
    assert not result.is_published() and result.rc==0
    assert 3<=transport.clock.now-start<=3.1
    publisher.close();loops=client.loop_count
    result.wait_for_publish(timeout=3)
    assert client.loop_count==loops
    assert len([entry for entry in client.calls if isinstance(entry,tuple)])==1


@pytest.mark.parametrize('option',[{'publish_rc':mqtt.MQTT_ERR_NO_CONN},{'drop':True}])
def test_disconnection_or_no_conn_cannot_leave_a_reusable_queued_resume(transport,option):
    transport.options.update(option)
    publisher=OneAttemptPublisher(ENDPOINT).open();client=transport.clients[0]
    result=publisher.publish('device/TEST/request','resume');result.wait_for_publish(timeout=5)
    assert result.rc!=0 and not result.is_published()
    publisher.close();old_loops=client.loop_count
    transport.options.clear()
    next_attempt=OneAttemptPublisher(ENDPOINT).open()
    assert client.loop_count==old_loops and next_attempt._client is not client
    with pytest.raises(RuntimeError):publisher.publish('device/TEST/request','again')
    next_attempt.close()


def test_publication_exception_closes_channel_without_leaking_secrets(transport):
    transport.options['publish_error']=True
    publisher=OneAttemptPublisher(ENDPOINT).open()
    with pytest.raises(RuntimeError) as error:publisher.publish('device/TEST/request','resume')
    assert 'uncertain' in str(error.value)
    assert all(secret not in str(error.value) for secret in ['private-printer','private-user','private-code'])
    assert transport.clients[0].connection.closed and publisher._client is None


def test_closed_or_unopened_channel_cannot_publish(transport):
    publisher=OneAttemptPublisher(ENDPOINT)
    with pytest.raises(RuntimeError,match='unavailable'):publisher.publish('device/TEST/request','resume')
    publisher.close()
    with pytest.raises(RuntimeError,match='cannot be reused'):publisher.open()
    assert transport.clients==[]
