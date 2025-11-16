import os
from dotenv import load_dotenv

# Load environment variables FIRST
load_dotenv()

from app import create_app # Import the factory function

# We assume FLASK_ENV is set to 'development' or use the default here
app = create_app()

if __name__ == '__main__':
    # The factory calls db.create_all() inside app_context
    app.run(
        debug=os.getenv('FLASK_DEBUG', 'True').lower() == 'true',
        port=int(os.getenv('PORT', 5000))
    )