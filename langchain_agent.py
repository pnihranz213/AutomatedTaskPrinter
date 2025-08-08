#!/usr/bin/env python3
"""LangChain-based email task extraction agent with vector DB deduplication."""

import os
import datetime
import base64
import time
from typing import List, Dict, Any
from dataclasses import dataclass

from dotenv import load_dotenv
from pydantic import BaseModel, Field

# LangChain imports
from langchain.schema import Document
from langchain_community.vectorstores import Chroma
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.chains import LLMChain
from langchain.prompts import PromptTemplate

# Free model imports
try:
    from langchain_community.llms import Ollama
    from langchain_community.embeddings import OllamaEmbeddings
    OLLAMA_AVAILABLE = True
except ImportError:
    OLLAMA_AVAILABLE = False

try:
    from langchain_openai import ChatOpenAI, OpenAIEmbeddings
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False

try:
    from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

# Gmail API imports
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Local imports
from src.task_card_generator import (
    create_task_pdf,
    create_task_image,
    print_to_thermal_printer,
)
from src.task_card_generator.html_generator import create_task_html_image

# Load environment variables
load_dotenv()


@dataclass
class ExtractedTask:
    """Task extracted from email."""
    title: str
    description: str
    priority: str  # "high", "medium", "low"
    due_date: str
    source_email: str
    confidence: float


class TaskExtractor:
    """LangChain-based task extraction from emails."""
    
    def __init__(self, use_local_model: bool = False, test_mode: bool = False):
        """Initialize TaskExtractor with choice of models."""
        self.test_mode = test_mode
        self.last_request_time = 0  # Track last API request time for rate limiting
        if test_mode:
            print("🧪 TEST MODE: No printing, showing debug output only")
        
        # First try Gemini (best for JSON parsing)
        if GEMINI_AVAILABLE:
            print("🚀 Using Google Gemini (excellent JSON parsing)")
            print("⏱️ Rate limiting enabled for free tier (2 second delays)")
            gemini_api_key = os.getenv("GOOGLE_GEMINI_API_KEY")
            self.llm = ChatGoogleGenerativeAI(
                model="gemini-1.5-flash",
                temperature=0.0,  # Use 0.0 for more consistent JSON output
                google_api_key=gemini_api_key,
                convert_system_message_to_human=True  # Better compatibility
            )
            self.embeddings = GoogleGenerativeAIEmbeddings(
                model="models/embedding-001",
                google_api_key=gemini_api_key
            )
        elif use_local_model and OLLAMA_AVAILABLE:
            print("🤖 Using local Ollama model (free)")
            self.llm = Ollama(
                model="llama3.2:3b",  # Free local model
                temperature=0.1,
            )
            self.embeddings = OllamaEmbeddings(
                model="nomic-embed-text"  # Free local embeddings
            )
        elif OPENAI_AVAILABLE and os.getenv("OPENAI_API_KEY"):
            print("🤖 Using OpenAI models (paid)")
            self.llm = ChatOpenAI(
                model="gpt-4o-mini",
                temperature=0.1,
                openai_api_key=os.getenv("OPENAI_API_KEY")
            )
            self.embeddings = OpenAIEmbeddings(
                openai_api_key=os.getenv("OPENAI_API_KEY")
            )
        else:
            print("❌ No available AI models found!")
            print("💡 Install Ollama for free local models or set OPENAI_API_KEY")
            raise ValueError("No AI models available")
        
        # Initialize vector store for deduplication
        try:
            self.vector_store = Chroma(
                collection_name="printed_tasks",
                embedding_function=self.embeddings,
                persist_directory="./task_vectors"
            )
        except Exception as e:
            print(f"⚠️ Vector store initialization error: {e}")
            print("💡 Creating simple in-memory fallback")
            self.vector_store = None
        
        # Task extraction prompt - optimized for Gemini with strict filtering
        self.task_prompt = PromptTemplate(
            input_variables=["email_content", "sender", "subject", "date"],
            template="""You are an expert task extraction assistant. Analyze this email and extract ONLY actionable tasks that require the recipient to take specific action.

Email Details:
Subject: {subject}
From: {sender}
Date: {date}

Email Content:
{email_content}

CRITICAL FILTERING RULES - DO NOT extract tasks from:
- Promotional emails (sales, marketing, ads)
- Newsletters or announcements
- Security alerts or confirmations
- Account notifications
- Vacation/travel promotions
- Event announcements without specific action required
- General information or news
- Automated notifications

ONLY extract if the email:
- Requests a specific action from the recipient
- Has a deadline or due date
- Requires a response or deliverable
- Is a meeting request requiring preparation
- Is a work assignment or project task

IMPORTANT: You must respond with ONLY valid JSON in this exact format:

{{
  "tasks": [
    {{
      "title": "Brief task title (max 40 chars)",
      "description": "Detailed description of what needs to be done",
      "priority": "high",
      "due_date": "YYYY-MM-DD",
      "confidence": 0.9
    }}
  ]
}}

Rules:
1. Be VERY strict - when in doubt, DON'T extract a task
2. Priority must be exactly: "high", "medium", or "low"
3. Due date: use "YYYY-MM-DD" format or "flexible" if no specific date
4. Confidence: 0.8+ only for very clear actionable tasks
5. If NO actionable tasks found, return: {{"tasks": []}}
6. Do NOT include any text before or after the JSON

JSON Response:"""
        )
    
    def load_gmail_emails(self, max_results: int = 50) -> List[Document]:
        """Load recent Gmail emails using Google API."""
        try:
            # Gmail API scopes
            SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']
            
            creds = None
            # The file token.json stores the user's access and refresh tokens.
            if os.path.exists('token.json'):
                creds = Credentials.from_authorized_user_file('token.json', SCOPES)
            
            # If there are no (valid) credentials available, let the user log in.
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                else:
                    if not os.path.exists('credentials.json'):
                        print("❌ credentials.json file not found!")
                        print("💡 Please download it from Google Cloud Console")
                        return []
                    
                    flow = InstalledAppFlow.from_client_secrets_file(
                        'credentials.json', SCOPES)
                    creds = flow.run_local_server(port=0)
                
                # Save the credentials for the next run
                with open('token.json', 'w') as token:
                    token.write(creds.to_json())
            
            service = build('gmail', 'v1', credentials=creds)
            
            # Get message list
            results = service.users().messages().list(
                userId='me', maxResults=max_results, q='newer_than:1d'
            ).execute()
            
            messages = results.get('messages', [])
            documents = []
            
            print(f"📧 Processing {len(messages)} emails...")
            
            for i, message in enumerate(messages[:max_results]):
                try:
                    # Get full message
                    msg = service.users().messages().get(
                        userId='me', id=message['id'], format='full'
                    ).execute()
                    
                    # Extract headers
                    headers = {h['name']: h['value'] for h in msg['payload'].get('headers', [])}
                    
                    # Extract body
                    body = self._extract_email_body(msg['payload'])
                    
                    # Create document
                    doc = Document(
                        page_content=body,
                        metadata={
                            'id': message['id'],
                            'Subject': headers.get('Subject', ''),
                            'From': headers.get('From', ''),
                            'Date': headers.get('Date', ''),
                            'To': headers.get('To', '')
                        }
                    )
                    documents.append(doc)
                    
                    if (i + 1) % 10 == 0:
                        print(f"   Processed {i + 1}/{len(messages)} emails...")
                        
                except Exception as e:
                    print(f"⚠️ Error processing email {message['id']}: {e}")
                    continue
            
            print(f"✅ Successfully loaded {len(documents)} emails")
            return documents
            
        except Exception as e:
            print(f"❌ Error loading Gmail: {e}")
            print("💡 Make sure you have Gmail API credentials configured")
            return []
    
    def _extract_email_body(self, payload) -> str:
        """Extract text body from email payload."""
        body = ""
        
        if 'parts' in payload:
            for part in payload['parts']:
                if part['mimeType'] == 'text/plain':
                    data = part['body']['data']
                    body += base64.urlsafe_b64decode(data).decode('utf-8')
                elif part['mimeType'] == 'text/html':
                    # Fallback to HTML if no plain text
                    if not body:
                        data = part['body']['data']
                        body += base64.urlsafe_b64decode(data).decode('utf-8')
        else:
            if payload['mimeType'] == 'text/plain':
                data = payload['body']['data']
                body += base64.urlsafe_b64decode(data).decode('utf-8')
            elif payload['mimeType'] == 'text/html':
                data = payload['body']['data']
                body += base64.urlsafe_b64decode(data).decode('utf-8')
        
        return body[:2000]  # Limit body length
    
    def extract_tasks_from_email(self, email: Document) -> List[ExtractedTask]:
        """Extract tasks from a single email using LLM."""
        try:
            # Rate limiting for Gemini free tier
            current_time = time.time()
            time_since_last_request = current_time - self.last_request_time
            min_delay = 2.0  # 2 seconds between requests for free tier
            
            if time_since_last_request < min_delay:
                sleep_time = min_delay - time_since_last_request
                if self.test_mode:
                    print(f"   ⏱️ Rate limiting: waiting {sleep_time:.1f}s...")
                time.sleep(sleep_time)
            
            # Get email metadata
            metadata = email.metadata
            subject = metadata.get("Subject", "")
            sender = metadata.get("From", "")
            date = metadata.get("Date", "")
            
            # Create extraction chain
            chain = LLMChain(llm=self.llm, prompt=self.task_prompt)
            
            # Update request time
            self.last_request_time = time.time()
            
            # Extract tasks
            response = chain.run(
                email_content=email.page_content[:2000],  # Limit content
                sender=sender,
                subject=subject,
                date=date
            )
            
            # Debug output in test mode
            if self.test_mode:
                print(f"\n🔍 DEBUG - Email: {subject[:60]}")
                print(f"   From: {sender}")
                print(f"   Content preview: {email.page_content[:100]}...")
                print(f"   Raw LLM Response:")
                print(f"   {'-' * 40}")
                print(response)
                print(f"   {'-' * 40}")
            
            # Clean up response - remove any markdown formatting
            response = response.strip()
            if response.startswith("```json"):
                response = response[7:]
            if response.startswith("```"):
                response = response[3:]
            if response.endswith("```"):
                response = response[:-3]
            response = response.strip()
            
            # Parse JSON response
            import json
            try:
                task_data = json.loads(response)
                tasks = []
                
                for task_info in task_data.get("tasks", []):
                    if task_info.get("confidence", 0) >= 0.7:  # Only high-confidence tasks
                        task = ExtractedTask(
                            title=task_info["title"],
                            description=task_info["description"],
                            priority=task_info["priority"],
                            due_date=task_info["due_date"],
                            source_email=f"{sender}: {subject}",
                            confidence=task_info["confidence"]
                        )
                        tasks.append(task)
                        
                        if self.test_mode:
                            print(f"   ✅ Extracted task: {task.title} (confidence: {task.confidence})")
                
                if self.test_mode and not tasks:
                    print(f"   ❌ No high-confidence tasks found (threshold: 0.7)")
                    for task_info in task_data.get("tasks", []):
                        conf = task_info.get("confidence", 0)
                        print(f"      - {task_info.get('title', 'No title')} (confidence: {conf})")
                
                return tasks
                
            except json.JSONDecodeError as e:
                print(f"⚠️ JSON Parse Error for email: {subject[:50]}")
                print(f"   Raw response: {response[:200]}...")
                print(f"   Error: {e}")
                
                # Try to extract valid JSON from response if it's embedded
                if "{" in response and "}" in response:
                    start = response.find("{")
                    end = response.rfind("}") + 1
                    json_part = response[start:end]
                    try:
                        task_data = json.loads(json_part)
                        print(f"   ✅ Recovered JSON from response")
                        tasks = []
                        for task_info in task_data.get("tasks", []):
                            if task_info.get("confidence", 0) >= 0.7:
                                task = ExtractedTask(
                                    title=task_info["title"],
                                    description=task_info["description"],
                                    priority=task_info["priority"],
                                    due_date=task_info["due_date"],
                                    source_email=f"{sender}: {subject}",
                                    confidence=task_info["confidence"]
                                )
                                tasks.append(task)
                        return tasks
                    except:
                        pass
                
                return []
                
        except Exception as e:
            print(f"❌ Error extracting tasks from email: {e}")
            return []
    
    def is_duplicate_task(self, task: ExtractedTask, similarity_threshold: float = 0.85) -> bool:
        """Check if task is similar to previously printed tasks."""
        if not self.vector_store:
            # Simple fallback - check if exact title exists in memory
            return hasattr(self, '_printed_tasks') and task.title in self._printed_tasks
        
        try:
            # Rate limiting for embeddings API
            current_time = time.time()
            time_since_last_request = current_time - self.last_request_time
            min_delay = 1.0  # 1 second for embeddings
            
            if time_since_last_request < min_delay:
                sleep_time = min_delay - time_since_last_request
                time.sleep(sleep_time)
            
            # Search for similar tasks
            search_text = f"{task.title} {task.description}"
            similar_docs = self.vector_store.similarity_search_with_score(
                search_text, k=3
            )
            
            # Update request time
            self.last_request_time = time.time()
            
            for doc, score in similar_docs:
                similarity = 1 - score  # Convert distance to similarity
                if similarity >= similarity_threshold:
                    print(f"🔁 Duplicate task found (similarity: {similarity:.2f})")
                    print(f"   Current: {task.title}")
                    print(f"   Previous: {doc.page_content[:50]}...")
                    return True
            
            return False
            
        except Exception as e:
            print(f"⚠️ Error checking duplicates: {e}")
            return False
    
    def add_task_to_memory(self, task: ExtractedTask):
        """Add printed task to vector memory."""
        if not self.vector_store:
            # Simple fallback
            if not hasattr(self, '_printed_tasks'):
                self._printed_tasks = set()
            self._printed_tasks.add(task.title)
            print(f"💾 Added task to simple memory: {task.title}")
            return
        
        try:
            doc = Document(
                page_content=f"{task.title}: {task.description}",
                metadata={
                    "title": task.title,
                    "priority": task.priority,
                    "due_date": task.due_date,
                    "printed_at": datetime.datetime.now().isoformat(),
                    "source": task.source_email
                }
            )
            self.vector_store.add_documents([doc])
            print(f"💾 Added task to memory: {task.title}")
        except Exception as e:
            print(f"⚠️ Error adding task to memory: {e}")
    
    def create_and_print_task(self, task: ExtractedTask) -> bool:
        """Create task card and print it."""
        if self.test_mode:
            print(f"\n🧪 TEST MODE - Would print task: {task.title}")
            print(f"   Priority: {task.priority}")
            print(f"   Due: {task.due_date}")
            print(f"   Description: {task.description}")
            print(f"   Source: {task.source_email}")
            print(f"   Confidence: {task.confidence}")
            return True
        
        try:
            # Convert to format expected by existing printing system
            task_data = {
                "title": task.title,
                "description": task.description,
                "priority": task.priority.upper(),
                "due_date": task.due_date,
                "source": task.source_email
            }
            
            print(f"\n📄 Creating task card: {task.title}")
            
            # Create PDF for viewing
            pdf_path = create_task_pdf(task_data)
            if pdf_path:
                print(f"   📑 PDF saved: {pdf_path}")
            
            # Create image for printing
            image_path = create_task_html_image(task_data)
            if not image_path:
                # Fallback to PIL method
                image_path = create_task_image(task_data)
            
            if image_path:
                print(f"   🖼️ Image saved: {image_path}")
                
                # Print to thermal printer
                print("   🖨️ Sending to printer...")
                print_to_thermal_printer(image_path)
                print("   ✅ Printed successfully!")
                
                # Add to memory after successful print
                self.add_task_to_memory(task)
                return True
            else:
                print("   ❌ Could not create image")
                return False
                
        except Exception as e:
            print(f"   ❌ Printing failed: {e}")
            return False


def main():
    """Main entry point for LangChain email task extraction."""
    print("=" * 60)
    print("🚀 LANGCHAIN EMAIL TASK EXTRACTION AGENT")
    print("📧 Gmail → 🤖 AI → 📋 Tasks → 🖨️ Thermal Printer")
    print("=" * 60)
    
    # Check for test mode argument
    import sys
    test_mode = "--test" in sys.argv or "-t" in sys.argv
    
    # Initialize task extractor
    try:
        extractor = TaskExtractor(test_mode=test_mode)
    except ValueError as e:
        print(f"❌ {e}")
        print("\n💡 To use free models: Install Ollama from https://ollama.ai/")
        return
    
    try:
        # Load recent emails
        print("\n📥 Loading recent Gmail emails...")
        # Reduce email count in test mode to avoid rate limits
        max_emails = 5 if test_mode else 20
        if test_mode:
            print(f"🧪 Test mode: limiting to {max_emails} emails to avoid rate limits")
        
        emails = extractor.load_gmail_emails(max_results=max_emails)
        
        if not emails:
            print("❌ No emails loaded. Check your Gmail API setup.")
            print("\n🧪 DEMO MODE: Testing with sample data...")
            
            # Create sample email for testing
            sample_email = Document(
                page_content="Hi, can you please review the quarterly report by Friday? Also, don't forget about the team meeting tomorrow at 2 PM. Thanks!",
                metadata={
                    'Subject': 'Quarterly Report Review Needed',
                    'From': 'manager@example.com',
                    'Date': 'Thu, 7 Aug 2025 10:30:00',
                    'To': 'you@example.com'
                }
            )
            emails = [sample_email]
            print("✅ Using sample email for testing")
        
        # Extract tasks from emails
        print(f"\n🔍 Analyzing {len(emails)} emails for tasks...")
        print("⏱️ Rate limited to respect Gemini free tier (2s delays)")
        all_tasks = []
        
        for i, email in enumerate(emails, 1):
            subject = email.metadata.get("Subject", "Unknown")[:50]
            print(f"   📧 {i}/{len(emails)}: {subject}...")
            
            tasks = extractor.extract_tasks_from_email(email)
            all_tasks.extend(tasks)
            
            # Show progress with remaining time estimate
            if i < len(emails):
                remaining = len(emails) - i
                estimated_time = remaining * 2  # 2 seconds per email
                print(f"      ⏰ ~{estimated_time}s remaining ({remaining} emails left)")
        
        print(f"\n✅ Found {len(all_tasks)} potential tasks")
        
        if not all_tasks:
            print("❌ No actionable tasks found in recent emails")
            return
        
        # Process tasks - check duplicates and print new ones
        print("\n🔄 Processing tasks...")
        printed_count = 0
        duplicate_count = 0
        
        priority_map = {"high": "🔴 HIGH", "medium": "🟡 MEDIUM", "low": "🟢 LOW"}
        
        for i, task in enumerate(all_tasks, 1):
            print(f"\n📋 Task {i}: {task.title}")
            print(f"   Priority: {priority_map.get(task.priority, '❓ UNKNOWN')}")
            print(f"   Due: {task.due_date}")
            print(f"   Confidence: {task.confidence:.1%}")
            print(f"   Source: {task.source_email[:60]}...")
            
            # Check for duplicates
            if extractor.is_duplicate_task(task):
                print("   ⏭️ Skipping duplicate task")
                duplicate_count += 1
                continue
            
            # Print new task
            if extractor.create_and_print_task(task):
                printed_count += 1
            
            print("   " + "-" * 50)
        
        # Summary
        print(f"\n📊 SUMMARY:")
        print(f"   📧 Emails analyzed: {len(emails)}")
        print(f"   📋 Tasks found: {len(all_tasks)}")
        print(f"   🖨️ Tasks printed: {printed_count}")
        print(f"   🔁 Duplicates skipped: {duplicate_count}")
        
    except Exception as e:
        print(f"\n❌ Error: {str(e)}")
        import traceback
        traceback.print_exc()
    
    print("\n" + "=" * 60)
    print("🎉 Email task extraction complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
