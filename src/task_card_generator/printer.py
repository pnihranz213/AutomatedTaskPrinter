"""Thermal printer functionality."""

from escpos.printer import Win32Raw
import subprocess
import json


def get_available_printers():
    """Get list of available printers on Windows."""
    try:
        result = subprocess.run(
            ['powershell', '-Command', 'Get-Printer | Select-Object Name | ConvertTo-Json'],
            capture_output=True,
            text=True,
            check=True
        )
        printers = json.loads(result.stdout)
        if isinstance(printers, dict):
            return [printers['Name']]
        return [p['Name'] for p in printers]
    except Exception as e:
        print(f"Error getting printer list: {e}")
        return []


def find_thermal_printer():
    """Find the thermal printer among available printers."""
    printers = get_available_printers()
    
    # Look for common thermal printer names
    thermal_keywords = ['rongta', '80mm', 'thermal', 'receipt', 'pos']
    
    for printer in printers:
        printer_lower = printer.lower()
        if any(keyword in printer_lower for keyword in thermal_keywords):
            return printer
    
    # If no thermal printer found, return the first non-system printer
    system_printers = ['microsoft print to pdf', 'onenote', 'fax']
    for printer in printers:
        if not any(sys_printer in printer.lower() for sys_printer in system_printers):
            return printer
    
    return None


def print_to_thermal_printer(image_path):
    """Print image to thermal printer."""
    try:
        # Find the thermal printer
        printer_name = find_thermal_printer()
        
        if not printer_name:
            raise Exception("No thermal printer found")
        
        print(f"Using printer: {printer_name}")
        
        # Initialize printer
        printer = Win32Raw(printer_name)

        # Try different image implementations for better compatibility
        print("Printing image...")
        try:
            # First try: rasterFormat (most compatible)
            printer.image(image_path, impl="bitImageRaster", center=True)
            print("Used bitImageRaster method")
        except Exception as e1:
            print(f"bitImageRaster failed: {e1}")
            try:
                # Second try: bitImageColumn
                printer.image(image_path, impl="bitImageColumn", center=True)
                print("Used bitImageColumn method")
            except Exception as e2:
                print(f"bitImageColumn failed: {e2}")
                try:
                    # Third try: graphics (basic)
                    printer.image(image_path, center=True)
                    print("Used default method")
                except Exception as e3:
                    print(f"Default method failed: {e3}")
                    raise Exception(f"All image printing methods failed: {e1}, {e2}, {e3}")

        # Cut the paper
        printer.cut()

        print("Successfully printed to thermal printer!")

    except Exception as e:
        print(f"ERROR printing to thermal printer: {str(e)}")
        print("Available printers:")
        for p in get_available_printers():
            print(f"  - {p}")
        raise
