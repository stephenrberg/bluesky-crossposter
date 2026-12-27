# Use latest alpine-derived Python base image
FROM python:3.12

# Move to app directory

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg nodejs npm chromium \
    && rm -rf /var/lib/apt/lists/*

# Twitter posting runs crossposter.js via Puppeteer, which requires the global module
# at /usr/local/lib/node_modules/puppeteer and uses the system Chromium instead of downloading one
ENV PUPPETEER_SKIP_DOWNLOAD=1 \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium
RUN npm install -g --prefix /usr/local puppeteer && npm cache clean --force

# Install requirements
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy source to app directory
COPY . .

# Make sure run script is executable and has Unix line endings (Windows checkouts may use CRLF)
RUN sed -i 's/\r$//' ./run.sh && chmod +rxxx ./run.sh

EXPOSE 8099

CMD ["sh", "run.sh"]
