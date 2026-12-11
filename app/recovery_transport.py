"""One recovery publication per disposable MQTT connection, with no replay."""
from __future__ import annotations

import socket
import time
import uuid

import paho.mqtt.client as mqtt


class _Publication:
    def __init__(self, owner, info):
        self._owner=owner;self._info=info

    @property
    def rc(self):return self._owner._error_rc or self._info.rc

    def is_published(self):
        try:return bool(self._info.is_published())
        except (ValueError,RuntimeError):return False

    def wait_for_publish(self,timeout=5):
        deadline=time.monotonic()+min(8,max(0,float(timeout)))
        while (not self.is_published() and self.rc==mqtt.MQTT_ERR_SUCCESS
               and self._owner._connected and not self._owner._closed):
            remaining=deadline-time.monotonic()
            if remaining<=0:break
            if self._owner._pump(min(.1,remaining))!=mqtt.MQTT_ERR_SUCCESS:break


class OneAttemptPublisher:
    """An endpoint stays private and is discarded with its command channel."""
    def __init__(self,endpoint):
        self._endpoint=dict(endpoint);self._client=None
        self._opened=False;self._closed=False;self._connected=False
        self._connack=False;self._published=False;self._error_rc=0

    def _on_connect(self,client,userdata,flags,reason,properties):
        if client is not self._client:return
        self._connack=True;self._connected=not bool(getattr(reason,'is_failure',reason))

    def _on_disconnect(self,client,userdata,flags,reason,properties):
        if client is not self._client:return
        self._connected=False;self._error_rc=mqtt.MQTT_ERR_CONN_LOST

    def _pump(self,timeout):
        if self._closed or self._client is None:return mqtt.MQTT_ERR_NO_CONN
        try:rc=self._client.loop(timeout=timeout)
        except (OSError,ValueError,RuntimeError):rc=mqtt.MQTT_ERR_CONN_LOST
        if rc!=mqtt.MQTT_ERR_SUCCESS:
            self._error_rc=rc;self._connected=False
        return rc

    def open(self):
        if self._opened or self._closed:raise RuntimeError('A recovery command channel cannot be reused.')
        self._opened=True
        try:
            client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                client_id='printwatch-resume-'+uuid.uuid4().hex[:16],clean_session=True,
                protocol=mqtt.MQTTv311,reconnect_on_failure=False)
            self._client=client
            client.username_pw_set(self._endpoint['username'],self._endpoint['password'])
            client.tls_set_context(self._endpoint['tls_context']);client.connect_timeout=6
            client.on_connect=self._on_connect;client.on_disconnect=self._on_disconnect
            rc=client.connect(self._endpoint['host'],8883,keepalive=15)
            if rc!=mqtt.MQTT_ERR_SUCCESS:raise RuntimeError('connect')
            deadline=time.monotonic()+8
            while not self._connack:
                remaining=deadline-time.monotonic()
                if remaining<=0 or self._pump(min(.1,remaining))!=mqtt.MQTT_ERR_SUCCESS:
                    raise RuntimeError('connect')
            if not self._connected:raise RuntimeError('connect')
            return self
        except (OSError,ValueError,RuntimeError,KeyError,TypeError):
            self.close()
            raise RuntimeError('Cannot open the recovery MQTT command channel. No Resume was queued.') from None

    def publish(self,topic,payload,qos=1):
        if self._published:raise RuntimeError('Only one Resume publication is allowed on a recovery command channel.')
        if self._closed or not self._connected or self._client is None:
            raise RuntimeError('The recovery command channel is unavailable. No Resume was queued.')
        self._published=True
        if qos!=1:raise ValueError('The recovery command channel requires QoS 1.')
        try:return _Publication(self,self._client.publish(topic,payload,qos=1,retain=False))
        except (OSError,ValueError,RuntimeError):
            self.close()
            raise RuntimeError('Recovery Resume delivery is uncertain. Check fresh printer status before another attempt.') from None

    def close(self):
        if self._closed:return
        self._closed=True;self._connected=False;self._endpoint.clear()
        client,self._client=self._client,None
        if client is None:return
        try:connection=client.socket()
        except (OSError,ValueError,RuntimeError):connection=None
        if connection is not None:
            try:connection.shutdown(socket.SHUT_RDWR)
            except (OSError,ValueError):pass
            try:connection.close()
            except (OSError,ValueError):pass
        # The socket is closed first: disconnect cannot flush a queued Resume.
        try:client.disconnect()
        except (OSError,ValueError,RuntimeError):pass
