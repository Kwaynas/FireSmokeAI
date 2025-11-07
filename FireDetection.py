from ultralytics import YOLO
import glob
import os
import cv2
from picamera2 import Picamera2, Preview
from time import sleep
import serial
import RPi.GPIO as GPIO
import datetime
from flask import Flask, Response, render_template
from libcamera import controls
import logging

app = Flask(__name__)

def setupLogging():
    logging.basicConfig(filename=f'logs-{datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}.txt',
                        level=logging.INFO,
                        format='%(asctime)s - %(message)s',
                        datefmt='%Y-%m-%d %H:%M:%S')
    return logging

def initializeSource(isWebcam: bool = False):
    logger.info('Initializing Camera feed')
    if isWebcam == True:
        logger.info('USB camera detected.')
        cap = cv2.VideoCapture(0)
        logger.info('Initialized USB Camera.')
        return cap
    else:
        logger.info('RPi camera detected.')
        picam2 = Picamera2()
        config = picam2.create_still_configuration(main={"format": "RGB888"},
                                            lores={"size": (1920, 1080)},
                                            display="lores")
        picam2.configure(config)
        picam2.set_controls({"AwbEnable": True})
        picam2.set_controls({"AwbMode" : controls.AwbModeEnum.Auto})
        try:
            picam2.start_preview(Preview.DRM)
        except:
            picam2.start_preview(Preview.QT)
        finally:
            picam2.start(show_preview=True)
            logger.info('Initialized RPi camera.')
        return picam2

def getFrames(n, phoneNum, fireCount, smokeCount, sourceObj, isWebcam: bool = False):
    while True:
        if isWebcam == True:
            while sourceObj.isOpened():
                ret, frame = sourceObj.read()
                if not ret:
                    break
                return frame
            sourceObj.release()
        else:
            try:
                sourceObj.start_preview()
            except:
                pass
            finally:
                frame = sourceObj.capture_array("main")
                frame, fireCount, smokeCount = predict(frame, model, fireCount, smokeCount)
        yield frame
        fireCount, smokeCount = checkState(n, fireCount, smokeCount, phoneNum)

def frameToBytes(frame):
    ret, buffer = cv2.imencode('.jpg', frame)
    frame = buffer.tobytes()
    return frame

def addCounter(fireCount, smokeCount, res):
    detections = res.summary()
    for detection in detections:
        if detection['name'] == 'Fire' and detection['confidence'] > TRESHOLD2:
            fireCount += 1
        elif detection['name'] == 'smoke' and detection['confidence'] > TRESHOLD2:
            smokeCount += 1
    return fireCount, smokeCount

def checkState(n, fire, smoke, phoneNumber):
    print(f'Fire Count: {fire} | Smoke Count: {smoke}')
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if fire >= n:
        state = sendSMS(ser, f'Fire Detected: {now}', phoneNumber)
        logger.info(state)
        ringBuzzer(buzzerPin=buzzerPin)
        
        logger.info(f'Fire Detected {n} times: Positive Result')
        print('Fire Detected!')
        fire = 0
        
    if smoke >= n:
        state = sendSMS(ser, f'Smoke Detected: {now}', phoneNumber)
        logger.info(state)
        ringBuzzer(buzzerPin=buzzerPin)
        logger.info(f'Smoke Detected {n} times: Positive Result')
        print('Smoke Detected!')
        smoke = 0
    
    return fire, smoke

def predict(frame, model, fireCount, smokeCount):
    result = model.predict(frame, conf=TRESHOLD, verbose=False)[0]
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    if ('Fire' in result.to_csv()) and ('smoke' in result.to_csv()):
        annotatedFrameBytes = yieldResult(result, now)
        fireCount, smokeCount = addCounter(fireCount, smokeCount, result)
        logger.info(f'Fire Detected: Current count = {fireCount}')
        logger.info(f'Smoke Detected: Current count = {smokeCount}')
        return annotatedFrameBytes, fireCount, smokeCount
    
    elif ('Fire' in result.to_csv()):
        annotatedFrameBytes = yieldResult(result, now)
        fireCount, _ = addCounter(fireCount, smokeCount, result)
        logger.info(f'Fire Detected: Current count = {fireCount}')
        return annotatedFrameBytes, fireCount, smokeCount
    
    elif ('smoke' in result.to_csv()):
        annotatedFrameBytes = yieldResult(result, now)
        _, smokeCount = addCounter(fireCount, smokeCount, result)
        logger.info(f'Smoke Detected: Current count = {smokeCount}')
        return annotatedFrameBytes, fireCount, smokeCount
    
    else: # Reset
        frameByte = (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + 
                     frameToBytes(frame) + 
                     b'\r\n')
        if (fireCount > 0):
            logger.info(f'Resetting Fire counter.')
        if (smokeCount > 0):
            logger.info(f'Resetting Smoke counter.')
        fireCount = 0
        smokeCount = 0
        return frameByte, fireCount, smokeCount

def yieldResult(result, dt):
    annotated_frame = result.plot()
    cv2.imwrite(f'Both/Both-{dt}.jpg', annotated_frame)
    annotated_frame = frameToBytes(annotated_frame)
    return (b'--frame\r\n'b'Content-Type: image/jpeg\r\n\r\n' + annotated_frame + b'\r\n')   

def setup_serial():
    # Initialize the serial connection to the SIM900A
    ser = serial.Serial(
        port='/dev/serial0',  # Use the correct port for the Raspberry Pi 4B
        baudrate=115200,
        timeout=1,
    )
    return ser

def sendATCommand(ser, command):
    ser.write((command + "\r").encode())
    sleep(1)  # Wait for the module to respond
    response = ser.read(ser.in_waiting).decode()
    return response

def sendSMS(ser, message, phoneNumber):
    
    
    # Check communication
    sendATCommand(ser, "AT")  # Basic check to ensure the module is responding
    
    # Set SMS message format to text mode
    sendATCommand(ser, "AT+CMGF=1")
    
    # Send the SMS command
    sendATCommand(ser, f'AT+CMGS="{phoneNumber}"')
    
    # Send the message
    sendATCommand(ser, f'{message} + \x1A')

    # Read the response
    response = ser.read(ser.in_waiting).decode()
    print(response)
    
    if "OK" in response:
        return "Message sent successfully!"
    else:
        return "Failed to send message."

def ringBuzzer(buzzerPin):
    logger.info(f'Ringing Buzzer on pin {buzzerPin}')
    for i in range(3):
        print('Buzzer is ringing')
        GPIO.output(buzzerPin,GPIO.HIGH) #Buzzer On
        sleep(0.5)
        GPIO.output(buzzerPin,GPIO.HIGH) #Buzzer Off
        sleep(0.5)

def warmUp(secs):
    simStatus = False
    ser = setup_serial()
    while simStatus != True:
        logger.info('Sim Card initializing...')
        for n in range(secs):
            print(f'Sim Card initializing... {secs - n: >3} second/s left.')
            sleep(1)
        response = sendATCommand(ser, "AT")
        simStatus = 'OK' in response
    logger.info('Sim Card initialized.')
    print('Sim Card initialized')
    return ser
@app.route('/video_feed')
def video_feed():
    logger.info('Client successfully connected!')
    # Return the generated frames as a response
    return Response(getFrames(n, PHONENUM, fireCount, smokeCount, sourceObj, isWebcam), 
                    mimetype='multipart/x-mixed-replace; boundary=frame')



    
if __name__ == '__main__': 
    n = 10 # Times of Consecutive detections before sending SMS
    PHONENUM = '+639263220900'
    TRESHOLD = 0.5 # minimum allowed confidence level of prediction
    TRESHOLD2 = 0.5 # confidence level to consider (tunable)
    PATH = '/home/pi/FireSmoke' # Directory of project
    model = YOLO(f"{PATH}/best_ncnn_model", task='detect')
    isWebcam = False # Camera Used (Webcam = True; RPi Cam = False)

    # State initialization
    fireCount = 0
    smokeCount = 0

    #RPI GPIO Initialization
    GPIO.setwarnings(False)
    GPIO.setmode(GPIO.BOARD)
    buzzerPin=16
    GPIO.setup(buzzerPin,GPIO.OUT)
    logger = setupLogging()
    ser = warmUp(secs=120)
    logger.info(f'Model used: {PATH}/best_ncnn_model')
    logger.info(f'Minimum confidence level of detections: {TRESHOLD}')
    logger.info(f'SMS Receipient: {PHONENUM}')
    logger.info(f'# of Detections before sending SMS: {n}')
    logger.info(f'Buzzer pin #: {buzzerPin}')
    sourceObj = initializeSource(isWebcam=isWebcam)
    
    print('\n\nIP Address:')
    ip = os.system("hostname -I")
    print(':5000/video_feed\n\n')
    
    app.run(host='0.0.0.0', port=5000)