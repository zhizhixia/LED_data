"""命令行生产入口及同一线程内的 WPS/Excel 写入和清理。"""

import logging
import os
import sys
import threading
import time

from acquisition import Acquisition
from config import EXCEL_CONFIG, SERIAL_CONFIG, WPS_CONFIG
from port import SerialPortManager, VALUE_COUNT, print_available_ports


log = logging.getLogger("led.office")


def _office_modules():
    """仅在写表线程启动时加载 Windows COM 依赖。"""
    import pythoncom
    import win32com.client
    import win32process

    return pythoncom, win32com.client.DispatchEx, win32process


class WPSExcelManager:
    """管理当前线程打开的目标工作簿，不接管用户已有的工作簿。"""

    def __init__(self, file_path=None, sheet_name=None):
        """记录目标和重试参数，构造时不接触 Office。"""
        self.file_path = file_path or EXCEL_CONFIG["file_path"]
        self.sheet_name = sheet_name or EXCEL_CONFIG["sheet_name"]
        self.wps_app = self.workbook = self.worksheet = None
        self.last_reconnect_time = None
        self.reconnect_cooldown = WPS_CONFIG["reconnect_cooldown"]
        self.stop_event = threading.Event()
        self.status = "未连接"
        self.last_error = ""
        self._com = self._dispatch = self._process = None
        self._owns_app = False

    def initialize(self):
        """先初始化当前线程的 COM，部分初始化失败也在原线程清理。"""
        if self._com is not None:
            self.last_error = "表格连接尚未释放，不能重复初始化"
            log.error(self.last_error)
            return False
        self.status = "连接中"
        self.last_reconnect_time = None
        try:
            com, self._dispatch, self._process = _office_modules()
            com.CoInitialize()
            self._com = com
            if self._connect_to_wps():
                return True
        except Exception as exc:
            self.last_error = f"初始化 Office 失败：{exc}"
            log.error(self.last_error)
        self.cleanup()
        self.status = "连接失败"
        return False

    def _connect_to_wps(self):
        """按原有顺序请求独立实例，每次失败后先释放本次打开的对象。"""
        try:
            existing = set(self._process.EnumProcesses())
        except Exception as exc:
            existing = None
            log.warning("无法核实 Office 进程归属，结束时将保留应用：%s", exc)

        for name, description in WPS_CONFIG["app_names"]:
            if self.stop_event.is_set():
                return False
            try:
                self.wps_app = self._dispatch(name)
                self._open_workbook(existing)
                self.last_error = ""
                self.status = "已连接"
                log.info("已通过 %s (%s) 打开工作表“%s”", description, name, self.sheet_name)
                return True
            except Exception as exc:
                self.last_error = f"{name} 打开工作簿或工作表“{self.sheet_name}”失败：{exc}"
                log.warning(self.last_error)
                self._release_office(save=False)
        self.last_error = "无法打开目标表格，请检查 Office、文件及工作表，详见连接日志"
        log.error(self.last_error)
        self.status = "连接失败"
        return False

    def _open_workbook(self, existing):
        """拒绝接管已打开的同名簿，核对新进程后才允许最终退出应用。"""
        app = self.wps_app
        books = app.Workbooks
        count = books.Count
        if not count and not app.Visible and existing is not None:
            try:
                _, pid = self._process.GetWindowThreadProcessId(app.Hwnd)
                self._owns_app = bool(pid) and pid not in existing
            except Exception as exc:
                log.warning("无法确认表格窗口归属，结束时将保留应用：%s", exc)
        target = os.path.basename(self.file_path).casefold()
        for index in range(1, count + 1):
            if books.Item(index).Name.casefold() == target:
                raise RuntimeError("同名工作簿已打开，请先保存并关闭它")
        app.Visible = True
        # 仅在本次独占的新进程中抑制打开提示，不改变已有应用的设置。
        private_app = self._owns_app
        if private_app:
            alerts = app.DisplayAlerts
            app.DisplayAlerts = False
        try:
            opened = books.Open(self.file_path)
            # 打开返回到确认归属之间，任何异常都不能触发 Quit。
            self._owns_app = False
            if books.Count <= count:
                raise RuntimeError("无法确认新打开的工作簿归属，为避免误关已保留原窗口")
            self.workbook = opened
            self._owns_app = private_app
        finally:
            if private_app:
                app.DisplayAlerts = alerts
        if opened.ReadOnly:
            raise PermissionError("工作簿为只读，请检查文件占用和写入权限")
        self.worksheet = opened.Worksheets(self.sheet_name)

    def write_data_to_column_b(self, data):
        """一次赋值写入 B 列，不触碰保留行，不逐帧保存。"""
        if self._com is None:
            self.last_error = "尚未初始化表格连接，无法写入"
            log.error(self.last_error)
            return False
        if not 1 <= len(data) <= VALUE_COUNT:
            self.last_error = f"写入行数超出范围：{len(data)}，允许 1 至 {VALUE_COUNT} 行"
            log.error(self.last_error)
            return False
        address = f"B1:B{len(data)}"
        column = tuple((v,) for v in data)
        attempts = WPS_CONFIG["max_retries"]
        for attempt in range(1, attempts + 1):
            if self.stop_event.is_set():
                return False
            if self.worksheet is None or attempt > 1:
                self._reconnect()
            if self.stop_event.is_set():
                return False
            if self.worksheet is not None:
                try:
                    self.worksheet.Range(address).Value = column
                    self.status = "已连接"
                    self.last_error = ""
                    return True
                except Exception as exc:
                    self.last_error = f"写入 {address} 失败：{exc}"
            self.status = "写入失败"
            log.warning("第 %d/%d 次尝试，%s", attempt, attempts, self.last_error)
            if attempt < attempts and self.stop_event.wait(0.5):
                return False
        return False

    def _reconnect(self):
        """冷却期内保留原连接，期满后重开目标工作簿。"""
        now = time.monotonic()
        if (self.last_reconnect_time is not None
                and now - self.last_reconnect_time < self.reconnect_cooldown):
            return False
        self.last_reconnect_time = now
        self.status = "重连中"
        log.info("正在重新连接 WPS/Excel")
        self._release_office(save=False)
        if self.stop_event.wait(1):
            return False
        return self._connect_to_wps()

    def _release_office(self, save):
        """仅关闭自己打开的工作簿，保存失败时留下窗口供人工另存。"""
        app, book, owned = self.wps_app, self.workbook, self._owns_app
        self.worksheet = self.workbook = self.wps_app = None
        self._owns_app = False
        if book is not None:
            if save:
                try:
                    book.Save()
                    log.info("工作簿已保存")
                except Exception as exc:
                    self.last_error = f"保存工作簿失败，已保留窗口，请手动另存：{exc}"
                    log.error(self.last_error)
                    return False
            try:
                book.Close(SaveChanges=False)
            except Exception as exc:
                self.last_error = f"关闭工作簿失败，已保留应用：{exc}"
                log.error(self.last_error)
                return False
        if owned:
            try:
                if app.Workbooks.Count == 0:
                    app.Quit()
                else:
                    log.info("仍有其他工作簿，保留应用窗口")
            except Exception as exc:
                self.last_error = f"检查或退出表格应用失败：{exc}"
                log.error(self.last_error)
                return False
        return True

    def cleanup(self):
        """保存一次并释放引用，配对释放成功初始化的 COM，可重复调用。"""
        if self._com is None:
            return True
        self.status = "正在收尾"
        try:
            ok = self._release_office(save=True)
        finally:
            com, self._com = self._com, None
            self._dispatch = self._process = None
            try:
                com.CoUninitialize()
            except Exception as exc:
                self.last_error = f"释放 COM 失败：{exc}"
                log.error(self.last_error)
                ok = False
        self.status = "已断开" if ok else "收尾失败"
        return ok


def main():
    """保留命令行启动方式，在主线程写表，退出后由原批处理决定重启。"""
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="[%(levelname)s] %(message)s")
    task = Acquisition(SerialPortManager(), WPSExcelManager(), row_limit=EXCEL_CONFIG["data_rows"])
    log.info("启动 LED 采集，目标 %s，工作表 %s，写入 B1:B%d",
             EXCEL_CONFIG["file_path"], EXCEL_CONFIG["sheet_name"], task.write_rows)
    log.info("串口 %s，波特率 %s", SERIAL_CONFIG["port"], SERIAL_CONFIG["baud_rate"])
    try:
        print_available_ports()
    except Exception as exc:
        log.warning("串口枚举失败，继续尝试配置的端口：%s", exc)
    task.run()


if __name__ == "__main__":
    main()
