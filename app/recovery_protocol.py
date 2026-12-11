"""Bambu Studio 2.8.2.61's power-loss error-dialog Resume payload.

DeviceErrorDialog::RESUME_PRINTING -> MachineObject::command_hms_resume.
The firmware, not this app, owns reheating and restoring the interrupted job.
"""
from app.telemetry import integer

POWER_LOSS_PROMPT = 0x03008007


def power_loss_resume_body(printer):
    raw=printer.get('telemetry',{}).get('reported',{})
    ages=printer.get('report_meta',{}).get('field_ages',{})
    def fresh(key):return type(ages.get(key)) in {int,float} and 0<=ages[key]<90
    if not printer.get('fresh') or printer.get('state')!='PAUSE':
        raise ValueError('Wait for fresh paused printer status before power-loss recovery.')
    if not fresh('print_error') or integer(raw.get('print_error'),0)!=POWER_LOSS_PROMPT:
        raise ValueError('Wait for the active 0300-8007 power-loss prompt in this printer connection.')
    # P1S reports commonly omit job_id. Studio initializes it to an empty
    # string; never substitute task_id/subtask_id or a previous session's ID.
    job_id=''
    # An unchanged ID need not be retransmitted with each status delta.
    # field_ages is scoped to the current MQTT connection by BambuPrinter.
    # If this connection never reported an ID, use Studio's empty default,
    # including when an older display snapshot still contains a cached ID.
    age=ages.get('job_id')
    if 'job_id' in raw and type(age) in {int,float} and 0<=age<float('inf'):
        value=raw['job_id']
        if type(value) not in {int,str} or len(str(value))>128:
            raise ValueError('The printer reported an invalid recovery job ID.')
        job_id=str(value)
    return {'command':'resume','err':str(POWER_LOSS_PROMPT),'param':'reserve','job_id':job_id}
