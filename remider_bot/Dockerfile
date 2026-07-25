# Use an official lightweight Python runtime
FROM python:3.11-slim

# Prevent Python from writing .pyc files & enable unbuffered stdout logging[cite: 3]
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Set the working directory inside the container[cite: 3]
WORKDIR /app

# Copy requirement definition first to leverage Docker layer caching[cite: 3]
COPY requirements.txt .

# Install dependencies without local package caching[cite: 3]
RUN pip install --no-cache-dir -r requirements.txt

# Copy all project files into the working directory[cite: 3]
COPY . .

# Expose port 8080 for Render HTTP health checks[cite: 3]
EXPOSE 8080

# Command to launch the Telegram bot[cite: 3]
CMD ["python", "reminder_bot.py"]