#!/usr/bin/env python3
"""Exercise real one-epoch local training on synthetic diagnostics, never activate."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    with tempfile.TemporaryDirectory(prefix='printwatch-learning-smoke-') as directory:
        os.environ['PRINTWATCH_DATA']=directory
        os.environ['YOLO_CONFIG_DIR']=str(Path(directory)/'ultralytics')
        os.environ['MPLCONFIGDIR']=str(Path(directory)/'matplotlib')
        from PIL import Image,ImageDraw
        from app.config import DetectionConfig
        from app.detector import Detector
        from app.learning import LearningStore,Annotation,Box
        from app.training import TrainingJobs
        store=LearningStore();detector=Detector();jobs=TrainingJobs(store,detector)
        try:
            for group_index in range(3):
                for i in range(12):
                    label='failure' if i<6 else 'normal'
                    image=Image.new('RGB',(320,240),(35+group_index*25,i*12,90))
                    draw=ImageDraw.Draw(image)
                    draw.text((8,8),f'DIAGNOSTIC ONLY {group_index}-{i}',fill='white')
                    if label=='failure':draw.rectangle((64,48,192,168),outline=(255,120,30),width=4)
                    sample=store.capture(image,{},profile='diagnostic',source='upload',session=str(group_index),force=True)
                    store.annotate(sample,Annotation(label=label,print_group=f'diagnostic-print-{group_index}',boxes=[Box(box=[.2,.2,.6,.7])] if label=='failure' else []))
            job=jobs.start('diagnostic',DetectionConfig(engine='yolo',tiled=False),epochs=1,device='cpu')
            print(json.dumps({'started':job['id'],'synthetic_examples':36}),flush=True)
            deadline=time.monotonic()+300
            last=None
            while time.monotonic()<deadline:
                state=jobs.get(job['id'])
                progress=(state['status'],state['epoch'])
                if progress!=last:print(json.dumps({'status':progress[0],'epoch':progress[1]}),flush=True);last=progress
                if state['status'] not in {'queued','training','evaluating'}:break
                time.sleep(1)
            else:raise RuntimeError('Training smoke test timed out')
            if state['status']!='completed':
                print((jobs.root/job['id']/'training.log').read_text()[-6000:])
                raise RuntimeError(state.get('error'))
            jobs.thread.join(timeout=10)
            assert (jobs.root/job['id']/'candidate.pt').is_file()
            assert not state['can_activate'], 'Synthetic diagnostic model must not pass the failure recall gate'
            assert detector.checkpoint_version=='base'
            assert not (store.root/'active.json').exists()
            print(json.dumps({'status':'passed','actual_training_epochs':state['epoch'],'candidate_created':True,'gate_rejected_synthetic_model':True,'active_model':'base','printer_commands_sent':0},indent=2),flush=True)
        finally:
            jobs.close();store.close()


if __name__=='__main__':main()
