FROM python:3.12-slim

WORKDIR /app

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    gcc \
    g++ \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements
COPY requirements.txt .

# Install Python dependencies
RUN pip install --upgrade pip setuptools wheel && \
    pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir "pipecat-ai[webrtc]" opencv-python

# Copy entire project
COPY . .

# Create recordings directory
RUN mkdir -p recordings

# Expose WebRTC port
EXPOSE 8013

# Start WebRTC agent
CMD ["python", "-m", "webrtc.webrtc_agent", "--transport", "webrtc", "--host", "0.0.0.0", "--port", "8013"]