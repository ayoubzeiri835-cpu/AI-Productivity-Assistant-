# Phase 2 Plan: Google OAuth and Calendar Integration

## Goal
Enable each authenticated user to connect their Google account, authorize calendar access, and create a task as a Google Calendar event from the app.

---

## Phase 2 Scope
This phase will focus on:
- Google OAuth authentication
- storing Google credentials securely for each user
- creating calendar events from existing tasks
- exposing the feature in the Streamlit frontend

This phase will not include full two-way sync from Google Calendar back into the app.

---

## Step 1: Prepare Google Cloud configuration

### 1.1 Create a Google Cloud project
- Go to the Google Cloud Console.
- Create a new project for the AI Productivity Assistant.

### 1.2 Enable the Google Calendar API
- In the Google Cloud project, enable:
  - Google Calendar API

### 1.3 Configure OAuth consent screen
- Set the app type to External.
- Fill in basic app details.
- Add the required scopes:
  - `https://www.googleapis.com/auth/calendar.events`
  - optionally `https://www.googleapis.com/auth/calendar.readonly`

### 1.4 Create OAuth credentials
- Create OAuth 2.0 Client ID credentials.
- Choose Web application.
- Add the redirect URI:
  - `http://127.0.0.1:8000/api/v1/auth/google/callback`

> Important: the redirect URI must match the exact backend route and the URL the app is actually running on. For local development, this only works if FastAPI is running on `127.0.0.1:8000` and the callback route exists at `/api/v1/auth/google/callback`.

### 1.5 Add environment variables
Add these values to your environment or `.env` file:
- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REDIRECT_URI`
- `GOOGLE_SCOPES`

---

## Step 2: Add required Python packages
Install the necessary packages:

```bash
pip install google-auth google-auth-oauthlib google-api-python-client
```

Update [requirements.txt](requirements.txt) to include them.

---

## Step 3: Design the backend architecture

### 3.1 Create separate service modules
Use two separate modules instead of putting everything into one file:
- `app/services/google_oauth.py` for authentication and token handling
- `app/services/google_calendar.py` for Google Calendar API operations

This keeps the code easier to test and maintain.

### 3.2 Add a secure token storage model
Create or extend a model to persist:
- user id
- access token
- refresh token
- token expiry
- connected account email
- connection status

A simple starting point is to add a new model such as:
- `GoogleConnection`

This model should be linked to the user.

---

## Step 4: Implement the backend OAuth flow

### 4.1 Add an endpoint to start Google authorization
Create a backend endpoint such as:
- `GET /api/v1/auth/google/login`

Behavior:
- verify that the user is authenticated
- generate the Google OAuth authorization URL
- redirect the user to Google consent screen

### 4.2 Add the callback endpoint
Create a backend endpoint such as:
- `GET /api/v1/auth/google/callback`

Behavior:
- receive the authorization code from Google
- exchange it for tokens
- save the tokens for the current user
- return a success response or redirect to the frontend

### 4.3 Store tokens safely
When the callback succeeds:
- save the access token
- save the refresh token
- store token expiration time
- mark the user as connected to Google Calendar

### 4.4 Add token refresh logic
Implement logic to refresh the access token when it expires.

Use the refresh token from storage to request a new access token without requiring the user to reconnect.

---

## Step 5: Build the calendar service

### 5.1 Create a service for calendar operations
In `app/services/google_calendar.py`, implement functions for:
- `create_event(user, task)`
- `list_events(user)`
- `update_event(user, event_id, updates)`
- `delete_event(user, event_id)`

### 5.2 Create a calendar event from a task
The first version should support a simple mapping:
- task title -> event summary
- task description -> event description
- task deadline or selected date -> event start time
- event end time -> start time + estimated duration

If the task has no time value yet, use a default duration such as 1 hour.

### 5.3 Add a backend endpoint to create the event
Create an endpoint such as:
- `POST /api/v1/tasks/{task_id}/calendar`

Behavior:
- verify the task belongs to the current user
- verify the user has Google Calendar connected
- call the calendar service
- create a Google Calendar event
- return the created event metadata

---

## Step 6: Extend the task model if needed

### 6.1 Add optional calendar fields to the task
For a more flexible first version, you can add fields such as:
- `calendar_event_id`
- `calendar_event_link`
- `scheduled_at`

These values can be optional and added later if needed.

### 6.2 Keep the first version simple
A minimal version can work without changing the task schema by storing the calendar event ID only in the connection record or a separate event mapping model.

---

## Step 7: Add frontend integration in Streamlit

### 7.1 Add a Google Connect button
In [frontend/app.py](frontend/app.py), add a button for logged-in users to connect Google Calendar.

When clicked, the frontend should:
- call the backend OAuth start endpoint
- open the Google authorization page

### 7.2 Add a connection status indicator
Show whether the user is currently connected to Google Calendar.

Examples:
- Connected
- Not connected
- Connection error

### 7.3 Add an action per task
Add a button such as:
- “Add to Google Calendar”

When clicked:
- call the backend endpoint to create the event
- show a success message with the event link

### 7.4 Handle errors gracefully
Display helpful messages for:
- missing Google credentials
- authorization denied
- token refresh failure
- Google API permission issues

---

## Step 8: Add tests

### 8.1 Backend tests
Add tests for:
- the OAuth callback handler
- token storage logic
- event creation service
- authorization errors

### 8.2 Frontend smoke test
Verify that:
- the connect button appears for authenticated users
- clicking it opens the Google auth flow
- task-to-calendar creation works end to end

---

## Step 9: Run and verify the full flow

### 9.1 Verify authentication flow
- log in to the app
- connect Google account
- confirm Google redirects back successfully

### 9.2 Verify calendar event creation
- create or select a task
- click “Add to Google Calendar”
- confirm a calendar event appears in the user’s Google Calendar

### 9.3 Verify token refresh
- test that the app can still create events after the access token has expired

---

## Recommended implementation order
1. Add environment variables and dependencies
2. Create the Google OAuth backend endpoints
3. Create the token storage model
4. Add the calendar service module
5. Add the task-to-calendar endpoint
6. Add the Streamlit UI connection flow
7. Add tests and verify end to end

---

## Recommended first milestone
The first milestone should be:
- user logs in
- user connects Google Calendar
- one task becomes one Google Calendar event

That is the best initial target for this phase.
