import asyncio
import json
import sys
from playwright.async_api import async_playwright
from src.services.extractor import extract_form_schema

async def main():
    print("Attempting to connect to your running Chrome instance via CDP (localhost:9222)...")
    
    async with async_playwright() as p:
        try:
            # Connect to Chrome running with --remote-debugging-port=9222
            browser = await p.chromium.connect_over_cdp("http://localhost:9222")
            print("Connected successfully!")
            
            # Retrieve all open contexts and pages (tabs)
            contexts = browser.contexts
            if not contexts:
                print("Error: No browser contexts found. Make sure Chrome is open.")
                return
                
            pages = contexts[0].pages
            if not pages:
                print("Error: No open tabs detected in Chrome.")
                return
                
            # Display all open tabs to the user
            print("\nDetected open tabs:")
            for idx, page in enumerate(pages):
                try:
                    title = await page.title()
                    url = page.url
                    print(f"  [{idx}] {title[:50]}... ({url})")
                except Exception:
                    print(f"  [{idx}] [Unable to read tab information]")
            
            # Select target tab
            if len(pages) == 1:
                selected_idx = 0
                print(f"\nOnly one tab open. Auto-selecting [0].")
            else:
                choice = input(f"\nSelect the tab index containing the job form [0-{len(pages)-1}] (default 0): ").strip()
                if choice.isdigit() and 0 <= int(choice) < len(pages):
                    selected_idx = int(choice)
                else:
                    selected_idx = 0
                    print("Invalid selection or default used. Selecting tab [0].")
            
            target_page = pages[selected_idx]
            await target_page.bring_to_front()
            
            print(f"\nScanning active tab: {target_page.url}")
            print("Extracting form schema...")
            
            schema = await extract_form_schema(target_page)
            
            print("\n--- Extracted Schema ---")
            print(json.dumps(schema.model_dump(), indent=2))
            print(f"\nSuccess! Extracted {len(schema.fields)} fields.")
            
        except Exception as e:
            print(f"\nConnection Error: Could not connect to Chrome on port 9222.")
            print("Please ensure you have launched Chrome with remote debugging enabled:")
            print('  chrome.exe --remote-debugging-port=9222 --user-data-dir="C:\\temp\\chrome-dev-profile"')
            print(f"Details: {e}")
            
        finally:
            # We do NOT close the browser since it's the user's active session!
            print("\nFinished. Keeping your browser open.")

if __name__ == "__main__":
    asyncio.run(main())
