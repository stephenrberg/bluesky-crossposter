# Use latest alpine-derived Python base image
FROM python:3.12

# Move to app directory

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install requirements
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy source to app directory
COPY . .

# Make sure run script is executable and has Unix line endings (Windows checkouts may use CRLF)
RUN sed -i 's/\r$//' ./run.sh && chmod +rxxx ./run.sh

EXPOSE 8099

CMD ["sh", "run.sh"]
