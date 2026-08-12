# Streamlit frontend

This folder contains a Streamlit dashboard for the FastAPI productivity backend.

## Run it

1. Start the backend:
   ```bash
   uvicorn app.main:app --reload
   ```
2. In a second terminal, start the frontend:
   ```bash
   streamlit run frontend/app.py
   ```
3. Open the local Streamlit URL shown in the terminal.

## Notes

- The app uses the backend URL from the `BACKEND_URL` environment variable or defaults to `http://127.0.0.1:8000/api/v1`.
- Authentication is handled with JWT tokens from the backend.
