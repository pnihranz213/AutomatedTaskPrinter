# Receipt Printer Task Agent

A Python system for extracting tasks from Gmail and Google Calendar, deduplicating with vector embeddings, and printing them to a thermal receipt printer. Powered by AI (Gemini, OpenAI, or Ollama) and LangChain.

## Features
- Print tasks to USB thermal receipt printers
- Extract actionable tasks from Gmail and Google Calendar
- AI-powered task parsing and prioritization
- Duplicate detection using vector embeddings (ChromaDB)
- Supports Gemini, OpenAI, and Ollama models
- Easy CLI and agent workflows

## Quick Start

1. **Clone the repository**
   ```bash
   git clone https://github.com/CodingWithLewis/ReceiptPrinterAgent
   cd ReceiptPrinterAgent
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables**
   ```bash
   cp .env.example .env
   # Edit .env and add your API keys
   ```
   - `GOOGLE_GEMINI_API_KEY` for Gemini
   - `OPENAI_API_KEY` for OpenAI (optional)

### 4. Get Google Credentials
1. Go to https://console.cloud.google.com/
2. Create/select project
3. Enable Gmail and Google Calendar API
4. Create OAuth 2.0 credentials
5. Download as `credentials.json` in this folder

5. **Connect your USB thermal receipt printer**

## Usage

- **Extract tasks from Gmail and print**
  ```bash
  python langchain_agent.py
  ```
- **Extract tasks from Google Calendar and print**
  ```bash
  python calendar_task_printer.py
  ```
- **Create a task from text and print**
  ```bash
  python main.py
  ```

## Requirements
- Python 3.8+
- USB thermal receipt printer
- API keys for Gemini or OpenAI

## Environment Variables
- `GOOGLE_GEMINI_API_KEY` - Gemini API key
- `OPENAI_API_KEY` - OpenAI API key (optional)