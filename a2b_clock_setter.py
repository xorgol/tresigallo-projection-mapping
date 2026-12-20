import socket
import time

# Default values from the original system
HOST = '192.168.0.178'
PORT = 9998
FPGA_I2C_ADDR = 3
CLOCK_SOURCE_MAP = {
    0: 'Internal',
    1: 'Coaxial',
    2: 'Optical'
}

def create_connection(host=HOST, port=PORT):
    print(f"Connecting to {host}:{port}...")
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5.0)
    s.connect((host, port))
    print("Connected successfully.")
    return s

def read_reg(sock, i2c_addr, reg_addr, addr_width, data_width, bytesToRead):
    netbuffer = bytearray()
    netbuffer.append(0x0A) # Read request
    total_length = 14 + bytesToRead
    
    netbuffer.append((total_length >> 24) & 0xFF)
    netbuffer.append((total_length >> 16) & 0xFF)
    netbuffer.append((total_length >> 8) & 0xFF)
    netbuffer.append(total_length & 0xFF)
    
    netbuffer.append(i2c_addr)
    
    netbuffer.append((bytesToRead >> 24) & 0xFF)
    netbuffer.append((bytesToRead >> 16) & 0xFF)
    netbuffer.append((bytesToRead >> 8) & 0xFF)
    netbuffer.append(bytesToRead & 0xFF)
    
    netbuffer.append((reg_addr >> 8) & 0xFF)
    netbuffer.append(reg_addr & 0xFF)
    
    netbuffer.append(addr_width)
    netbuffer.append(data_width)
    
    sock.sendall(netbuffer)
    
    # Receive response
    response = bytearray(sock.recv(total_length))
    success_byte = response[12] if len(response) > 12 else 0
    data = response[14:] if len(response) >= 14 else bytearray()
    
    return success_byte, data

def write_reg(sock, i2c_addr, reg_addr, addr_width, data):
    netbuffer = bytearray()
    netbuffer.append(0x09) # Write request
    netbuffer.append(0x00) # Safeload
    netbuffer.append(i2c_addr)
    
    data_length = len(data)
    packet_len = 14 + data_length
    
    netbuffer.append((packet_len >> 24) & 0xFF)
    netbuffer.append((packet_len >> 16) & 0xFF)
    netbuffer.append((packet_len >> 8) & 0xFF)
    netbuffer.append(packet_len & 0xFF)
    
    netbuffer.append(addr_width) 
    
    netbuffer.append((data_length >> 24) & 0xFF)
    netbuffer.append((data_length >> 16) & 0xFF)
    netbuffer.append((data_length >> 8) & 0xFF)
    netbuffer.append(data_length & 0xFF)
    
    netbuffer.append((reg_addr >> 8) & 0xFF)
    netbuffer.append(reg_addr & 0xFF)
    
    netbuffer.extend(data)
    
    sock.sendall(netbuffer)

def get_madi_status(sock):
    # Read MADI register and extract the status
    success, data = read_reg(sock, FPGA_I2C_ADDR, 0x1A, 1, 1, 1)
    
    if not data:
        print("Failed to read MADI status.")
        return None
        
    madi_status_bin = format(data[0], '08b')
    coax_sync = int(madi_status_bin[-1])
    opt_sync = int(madi_status_bin[-2])
    clock_source_val = int(madi_status_bin[-4:-2], 2)
    
    print("\n--- Current Clock Status ---")
    print(f"Coaxial Sync : {'Yes' if coax_sync else 'No'}")
    print(f"Optical Sync : {'Yes' if opt_sync else 'No'}")
    print(f"Clock Source : {CLOCK_SOURCE_MAP.get(clock_source_val, 'Unknown')} ({clock_source_val})")
    print("----------------------------\n")
    
    return clock_source_val

def set_clock_source_coaxial(sock):
    # 0 = Internal, 1 = Coaxial, 2 = Optical
    target_source = 1 
    print(f"Setting clock source to Coaxial ({target_source})...")
    
    # 0, 52, source are the payload bytes
    payload = bytes([0, 52, target_source])
    write_reg(sock, FPGA_I2C_ADDR, 0, 0, payload)
    
    # The original code expects a 1-byte response after setting
    try:
        sock.recv(1)
        print("Clock source updated successfully.")
    except socket.timeout:
        print("Warning: No acknowledgment received from device, but command was sent.")

import sys

if __name__ == '__main__':
    sock = None
    success = False
    try:
        sock = create_connection()
        
        # Read current status
        current_source = get_madi_status(sock)
        
        # Set to coaxial if it's not already
        if current_source != 1:
            set_clock_source_coaxial(sock)
            time.sleep(0.5) # Give it a moment to apply
            
            # Verify the change
            print("Verifying new clock status:")
            new_source = get_madi_status(sock)
            if new_source == 1:
                success = True
        else:
            print("Clock source is already set to Coaxial. No changes made.")
            success = True
            
    except Exception as e:
        print(f"Error occurred: {e}")
    finally:
        if sock:
            sock.close()
            print("Connection closed.")
            
    if not success:
        sys.exit(1)
