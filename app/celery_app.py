# app/celery_app.py
from celery import Celery
from . import create_app
from .utils import fetch_and_process_scam_data # <<< IMPORT FUNGSI DARI UTILS
from flask import current_app
import os

# Fungsi untuk mencipta Celery App
def create_celery_app():
    # 1. Celery Instance
    # Ambil konfigurasi dari .env
    celery_app = Celery(
        'chatsentri_tasks',
        broker=os.getenv('CELERY_BROKER_URL'),
        backend=os.getenv('CELERY_RESULT_BACKEND')
    )

    # 2. Flask Context
    app = create_app()
    
    # Wariskan konfigurasi dari Flask app ke Celery
    celery_app.conf.update(app.config)

    # Ini penting: Pastikan Celery Task berjalan dengan Flask app context
    class ContextTask(celery_app.Task):
        def __call__(self, *args, **kwargs):
            with app.app_context():
                return self.run(*args, **kwargs)

    celery_app.Task = ContextTask
    
    # 3. Konfigurasi Jadual Harian (Periodic Tasks)
    celery_app.conf.beat_schedule = {
        'run-daily-scam-fetch': {
            'task': 'app.celery_app.fetch_daily_insights_task',
            'schedule': 86400.0, # 24 jam dalam saat
            # 'schedule': 60.0, # Untuk ujian: 60 saat (tukar untuk pengujian)
            'args': ()
        },
    }
    
    celery_app.conf.timezone = 'UTC' 

    return celery_app

# Celery task definition (Diikat pada instance Celery)
celery_app = create_celery_app()

@celery_app.task
def fetch_daily_insights_task():
    """Tugas harian untuk fetch dan proses data scam."""
    
    # Panggil fungsi utama dari utils
    try:
        new_articles = fetch_and_process_scam_data() 
        current_app.logger.info(f"Task finished. {len(new_articles)} new articles processed.")
        return {'status': 'Success', 'count': len(new_articles)}
    except Exception as e:
        current_app.logger.error(f"Daily insight task failed: {e}")
        return {'status': 'Failed', 'error': str(e)}