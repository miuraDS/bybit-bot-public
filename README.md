# Bybit Trading Bot

**Note on Trading Algorithm:** This repository is a public version of a private cryptocurrency trading bot. The core trading algorithm, which contains proprietary logic, has been removed and replaced with a dummy example for demonstration purposes. This allows for showcasing the bot's architecture, data handling, and exchange integration without revealing the sensitive trading strategy.

## Trading History

The following is a time-series graph showing the trading history of this bot:

![Trading Screenshot](./images/trading_screenshot.png)

## Getting Started

### Prerequisites

- Python 3.13
- A Bybit account

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/miuraDS/bybit_bot.git
   ```
2. Install the dependencies:
   ```bash
   pip install -r requirements.txt
   ```

### Configuration

1.  Create a `.env` file in the root directory.
2.  Add your Bybit API keys to the `.env` file:
    ```
    BYBIT_API_KEY="YOUR_API_KEY"
    BYBIT_SECRET_KEY="YOUR_SECRET_KEY"
    ```

### Usage

You can run the bot in two ways: directly on your local machine or within a Docker container.

#### Running Locally

To run the bot directly on your machine, execute the following command:

```bash
python -m src.bybit_bot.runner
```

#### Running with Docker

Using Docker is the recommended way to run the bot in a stable and consistent environment.

##### Using Docker Compose (Recommended)

The easiest way to run the bot with Docker is to use Docker Compose.

The `docker-compose.yml` file expects your environment file with the API keys to be at `config/env/.env`.

Run the following command from the root of the project:

```bash
docker-compose -f docker/docker-compose.yml up --build -d
```

This will build the Docker image and run the container in the background. To stop the container, run:

```bash
docker-compose -f docker/docker-compose.yml down
```

##### Using `docker run`

Alternatively, you can build and run the container manually.

1.  **Build the Docker image:**
    ```bash
    docker build -t bybit-bot -f docker/Dockerfile .
    ```

2.  **Run the Docker container:**
    Make sure you have a `.env` file with your API keys at the root of the project.
    ```bash
    docker run --env-file .env bybit-bot
    ```

## Disclaimer

This bot is for educational purposes only. Use it at your own risk.
