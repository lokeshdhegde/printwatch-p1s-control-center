"""Keep illumination on for active jobs, independently of camera monitoring."""
import threading
import time
import uuid

ACTIVE={'PREPARE','SLICING','RUNNING','PAUSE'}
RETRY_SECONDS=15
ERROR_RETRY_SECONDS=60


class AutomaticLight:
    def __init__(self):
        self.lock=threading.RLock();self.enabled=False;self.scope=None;self.session=None
        self.next_attempt=0;self.ticket=None;self.error=None;self.reported=None
        self.phase='off';self.message='Automatic chamber lighting is off.'

    def context(self,serial,config):
        with self.lock:
            if self.scope!=serial or self.enabled!=config.enabled:
                self.scope=serial;self.enabled=config.enabled;self.session=None;self.next_attempt=0;self.ticket=None;self.error=None
                self.phase='waiting' if self.enabled else 'off'
                self.message='Waiting for an active print and fresh light status.' if self.enabled else 'Automatic chamber lighting is off.'

    @staticmethod
    def mode(printer):return printer.get('telemetry',{}).get('hardware',{}).get('chamber_light')

    @staticmethod
    def fresh_light(printer):
        age=printer.get('report_meta',{}).get('field_ages',{}).get('lights_report')
        return type(age) in {int,float} and 0<=age<30

    def observe(self,printer,*,busy=False,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            self.reported=self.mode(printer)
            if not self.enabled:return None
            session=printer.get('report_meta',{}).get('session')
            if session and session!=self.session:
                self.session=session;self.next_attempt=0;self.ticket=None;self.error=None
            if not printer.get('fresh'):
                self.phase='waiting';self.message='Waiting for fresh printer status.';return None
            if printer.get('state') not in ACTIVE:
                self.next_attempt=0;self.ticket=None;self.error=None
                self.phase='waiting';self.message='Ready for the next print. The light will be kept on during active or paused jobs.';return None
            if not self.fresh_light(printer) or self.reported not in {'on','off'}:
                self.phase='waiting';self.message='Waiting for a fresh chamber-light report.';return None
            if self.reported=='on':
                self.phase='on';self.message='Printer reports the chamber light is on.';self.error=None;return None
            if busy or self.ticket:
                self.phase='waiting';self.message='Waiting for the current printer action to finish.';return None
            if now<self.next_attempt:
                self.phase='attention' if self.error else 'confirming'
                self.message=self.error or 'Light-on request delivered. Waiting for the printer light report.';return None
            self.next_attempt=now+RETRY_SECONDS;self.ticket=uuid.uuid4().hex
            self.phase='requesting';self.message='Turning the chamber light on for the active print.'
            return {'ticket':self.ticket,'session':session}

    def authorize(self,request,printer,*,busy=False):
        with self.lock:
            if (not self.enabled or request['ticket']!=self.ticket or request['session']!=printer.get('report_meta',{}).get('session')
                    or not printer.get('fresh') or printer.get('state') not in ACTIVE or busy
                    or not self.fresh_light(printer) or self.mode(printer)!='off'):
                raise RuntimeError('Automatic light request withdrawn because the setting, print, light status or connection changed.')

    def finish(self,request,*,error=None,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            if request['ticket']!=self.ticket:return
            self.ticket=None
            if error:
                self.error=str(error);self.next_attempt=now+ERROR_RETRY_SECONDS;self.phase='attention';self.message=self.error
            else:
                self.error=None;self.phase='confirming';self.message='Light-on request delivered. Waiting for the printer light report.'

    def snapshot(self):
        with self.lock:
            return {'enabled':self.enabled,'phase':self.phase,'message':self.message,'reported_mode':self.reported,
                    'error':self.error,'action_in_progress':bool(self.ticket)}
