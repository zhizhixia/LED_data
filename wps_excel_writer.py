"""后台采集串口数据，主线程把最新快照写入 WPS/Excel 的 B 列。"""

import win32com.client
import pythoncom
import time
import threading
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import EXCEL_CONFIG, SERIAL_CONFIG, WPS_CONFIG
from port import SerialPortManager, print_available_ports

global_data = [0.0] * EXCEL_CONFIG["data_rows"]
data_lock = threading.Lock()
running = True
data_ready = threading.Event()
frame_count = 0
serial_manager = None


def update_global_data():
    """发布最新有效数据；只有连接标志为假时才尝试重连。"""
    global global_data, serial_manager, frame_count, running

    MAX_RECONNECT_RETRIES = 5
    reconnect_attempts = 0
    
    while running:
        if serial_manager and serial_manager.is_connected:
            reconnect_attempts = 0
            new_data = serial_manager.read_frame_blocking(EXCEL_CONFIG["data_rows"])
            
            if new_data:
                validated_data = []
                for value in new_data:
                    try:
                        validated_data.append(round(float(value), 4))
                    except (ValueError, TypeError):
                        validated_data.append(0.0)
                
                with data_lock:
                    global_data = validated_data[:EXCEL_CONFIG["data_rows"]]
                    frame_count += 1
                print(f"[INFO] 串口数据已更新: {global_data}")
                data_ready.set()
            else:
                print("[WARNING] 串口无数据或数据格式不正确")
        else:
            reconnect_attempts += 1
            if reconnect_attempts > MAX_RECONNECT_RETRIES:
                print(f"[ERROR] 重连失败超过 {MAX_RECONNECT_RETRIES} 次，停止重连")
                running = False
                break
            print(f"[WARNING] 串口未连接，尝试重连 ({reconnect_attempts}/{MAX_RECONNECT_RETRIES})...")
            serial_manager.reconnect()
            time.sleep(1)


class WPSExcelManager:
    """在调用线程内管理 WPS/Excel 的 COM 对象和目标工作簿。"""
    
    def __init__(self, file_path=None, sheet_name=None):
        """记录目标文件和工作表，不打开应用。"""
        self.file_path = file_path or EXCEL_CONFIG["file_path"]
        self.sheet_name = sheet_name or EXCEL_CONFIG["sheet_name"]
        self.wps_app = None
        self.workbook = None
        self.worksheet = None
        self.last_reconnect_time = 0
        self.reconnect_cooldown = WPS_CONFIG["reconnect_cooldown"]

    def initialize(self):
        """先初始化当前线程的 COM，再打开工作簿；失败时记日志并返回 False。"""
        try:
            pythoncom.CoInitialize()
            self._connect_to_wps()
            print("[INFO] WPS Excel管理器初始化成功")
            return True
        except Exception as e:
            print(f"[ERROR] 初始化失败: {e}")
            return False

    def _connect_to_wps(self):
        """按配置顺序尝试 COM 应用，直到成功打开指定工作表。"""
        for app_name, app_desc in WPS_CONFIG["app_names"]:
            try:
                self.wps_app = win32com.client.Dispatch(app_name)
                self.wps_app.Visible = True
                self.wps_app.DisplayAlerts = False
                
                self._open_workbook()
                print(f"[INFO] 成功连接到 {app_desc} ({app_name}) 并打开文件")
                return
            except Exception as e:
                continue
        
        raise Exception("无法连接到WPS表格或Excel，请确保已安装WPS Office或Microsoft Office")

    def _open_workbook(self):
        """打开已有工作簿；打开或查找工作表失败时记录原因并重新抛出。"""
        try:
            self.workbook = self.wps_app.Workbooks.Open(self.file_path)
            try:
                self.worksheet = self.workbook.Worksheets(self.sheet_name)
                print(f"[INFO] 成功打开工作表: {self.sheet_name}")
            except Exception as e:
                print(f"[ERROR] 找不到工作表 '{self.sheet_name}': {e}")
                raise
        except Exception as e:
            print(f"[ERROR] 打开工作簿失败: {e}")
            raise

    def write_data_to_column_b(self, data):
        """从 B1 批量写入 data，不补齐、不清除余行，也不保存工作簿。

        max_retries 是本次调用的总尝试次数；次数用完仍未写成时返回 False。
        """
        max_retries = WPS_CONFIG["max_retries"]
        retry_count = 0
        
        while retry_count < max_retries:
            try:
                if self.worksheet is None:
                    self._reconnect()
                
                start_cell = self.worksheet.Cells(1, 2)
                end_cell = self.worksheet.Cells(len(data), 2)
                self.worksheet.Range(start_cell, end_cell).Value = [[v] for v in data]

                print(f"[INFO] 数据写入成功: {data}")
                return True
                
            except Exception as e:
                retry_count += 1
                print(f"[WARNING] 写入数据失败 (尝试 {retry_count}/{max_retries}): {e}")
                
                if retry_count < max_retries:
                    time.sleep(0.5)
                    self._reconnect()
                else:
                    print("[ERROR] 达到最大重试次数，写入失败")
                    return False
        
        return False

    def _reconnect(self):
        """冷却期外尝试重开工作簿；关闭旧工作簿时不保存，重连失败只记日志。"""
        current_time = time.time()
        if current_time - self.last_reconnect_time < self.reconnect_cooldown:
            return
        
        self.last_reconnect_time = current_time
        print("[INFO] 尝试重新连接WPS...")
        
        try:
            if self.workbook:
                try:
                    self.workbook.Close(SaveChanges=False)
                except Exception:
                    pass
            
            if self.wps_app:
                try:
                    self.wps_app.Quit()
                except Exception:
                    pass
            
            time.sleep(1)
            self._connect_to_wps()
            print("[INFO] 重连成功")
            
        except Exception as e:
            print(f"[ERROR] 重连失败: {e}")

    def cleanup(self):
        """先尝试保存再关闭；保存失败会跳过 Close，但仍尝试退出应用和释放 COM。"""
        try:
            if self.workbook:
                self.workbook.Save()
                self.workbook.Close(SaveChanges=True)
                print("[INFO] 工作簿已保存并关闭")
        except Exception as e:
            print(f"[WARNING] 关闭工作簿时出错: {e}")
        
        try:
            if self.wps_app:
                self.wps_app.Quit()
                print("[INFO] WPS应用程序已退出")
        except Exception as e:
            print(f"[WARNING] 退出WPS时出错: {e}")
        
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def main():
    """启动串口采集，在主线程消费快照；连续写入失败达到上限后退出。"""
    global running, serial_manager
    
    print("=" * 50)
    print("WPS Excel 数据写入程序启动")
    print(f"目标文件: {EXCEL_CONFIG['file_path']}")
    print(f"目标工作表: {EXCEL_CONFIG['sheet_name']}")
    print(f"数据行数: {EXCEL_CONFIG['data_rows']}")
    print(f"串口: {SERIAL_CONFIG['port']}, 波特率: {SERIAL_CONFIG['baud_rate']}")
    print("=" * 50)
    
    print_available_ports()
    
    serial_manager = SerialPortManager()
    
    if not serial_manager.connect():
        print("[ERROR] 串口连接失败，程序退出")
        return
    
    print(f"[INFO] 串口状态: {serial_manager.get_connection_status()}")
    
    data_thread = threading.Thread(target=update_global_data, daemon=True)
    data_thread.start()
    print("[INFO] 数据更新线程已启动")
    
    excel_manager = WPSExcelManager()
    
    if not excel_manager.initialize():
        print("[ERROR] 无法初始化WPS Excel管理器，程序退出")
        running = False
        serial_manager.disconnect()
        return
    
    last_frame = 0
    consecutive_write_fails = 0
    MAX_WRITE_FAILS = 3

    try:
        while running:
            data_ready.wait(timeout=10.0)
            if not running:
                break
            
            with data_lock:
                current_frame = frame_count
                if current_frame == last_frame:
                    data_ready.clear()
                    continue
                # 只取最新快照，不逐帧排队；本次写入失败也不会再消费同一帧号。
                data_to_write = global_data.copy()
                last_frame = current_frame
            
            data_ready.clear()
            if not excel_manager.write_data_to_column_b(data_to_write):
                consecutive_write_fails += 1
                print(f"[ERROR] WPS写入失败 ({consecutive_write_fails}/{MAX_WRITE_FAILS})")
                if consecutive_write_fails >= MAX_WRITE_FAILS:
                    print("[FATAL] WPS相继写入失败，程序主动退出，等待watchdog重启...")
                    running = False
                    break
            else:
                consecutive_write_fails = 0
            
    except KeyboardInterrupt:
        print("[INFO] 收到中断信号，正在停止程序...")
        running = False
    except Exception as e:
        print(f"[ERROR] 程序运行出错: {e}")
        running = False
    finally:
        serial_manager.disconnect()
        excel_manager.cleanup()
        print("[INFO] 程序已退出")


if __name__ == "__main__":
    main()
