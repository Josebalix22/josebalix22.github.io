#
# ThermostatServer-Simulator.py - This is the Python code that will be used
# to simulate the Thermostat Server. It will read the data that the
# thermostat is sending to the server over the serial port and print it
# to the screen.
#
# This script will loop until the user interrupts the program by
# pressing CTRL-C
#
#------------------------------------------------------------------
# Change History
#------------------------------------------------------------------
# Version   |   Description
#------------------------------------------------------------------
#    1          Initial Development
#------------------------------------------------------------------

import time
import serial

ser = serial.Serial(
        port='/dev/ttyUSB0',
        baudrate = 115200,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        bytesize=serial.EIGHTBITS,
        timeout=1
)

repeat = True

while repeat:
        try:
                dataline = ((ser.readline()).decode("utf-8")).lower()
                if(len(dataline) > 1):
                        print(dataline)
        except KeyboardInterrupt:
                repeat = False
