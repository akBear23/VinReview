-- Runs once, as superuser, in a new cluster. Shared by deploy/compose.yaml and scripts/devdb.py.
-- The app connects as vinreview_app. Only migrations connect as vinreview_owner.
\getenv owner_password DB_OWNER_PASSWORD
\getenv app_password DB_PASSWORD
CREATE ROLE vinreview_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE vinreview_app LOGIN PASSWORD :'app_password';
CREATE DATABASE vinreview OWNER vinreview_owner;
