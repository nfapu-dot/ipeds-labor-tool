# Image for APU's auto-deploy platform (Kubernetes; the container's own file
# system is read-only at run time, and it runs as a non-root user).
# The Hugging Face Space uses ./Dockerfile instead; the app code is the same.
FROM python:3.12-slim

# Install packages system-wide so nothing depends on a writable home folder.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /app
COPY . /app

# Everything the app writes at run time goes under /tmp:
#   HOME               Streamlit's own settings folder
#   MPLCONFIGDIR       matplotlib's cache (the Word brief's chart)
#   IPEDS_REPORTS_DIR  the Excel workbook, held only until it is served
ENV HOME=/tmp \
    MPLCONFIGDIR=/tmp/matplotlib \
    IPEDS_REPORTS_DIR=/tmp/ipeds-reports \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# No sign-in: the platform's address is reachable only from APU's network or
# VPN, and the data is public (the same app runs openly on Hugging Face).
# To put it behind APU's single sign-on (src/auth_cas.py), set these on the
# platform, not here:
#   CAS_SERVER_URL=https://cas.apu.edu/cas
#   APP_BASE_URL=https://ipeds-labor-tool.app.dev.apu.edu
#   CAS_ALLOWED_USERS=<optional, comma-separated account names>

USER 1000
EXPOSE 3000

# Health check for the platform: GET /_stcore/health returns 200 "ok".
# CORS/XSRF checks are off because the app sits behind the platform's proxy.
CMD ["streamlit", "run", "src/app_v2.py", \
     "--server.port=3000", "--server.address=0.0.0.0", \
     "--server.headless=true", \
     "--server.enableCORS=false", "--server.enableXsrfProtection=false", \
     "--browser.gatherUsageStats=false"]
