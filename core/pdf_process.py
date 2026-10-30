"""Resource controls for native PDF workers; this is not an OS sandbox."""
from __future__ import annotations
import os
import signal
import subprocess
import sys
import threading

MAX_WORKER_RSS_KIB = 768 * 1024

class PDFWorkerFailure(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def run_pdf_worker(script, body, options, timeout=70):
    if os.environ.get('QUANT_PDF_ENABLED', '1') != '1':
        raise PDFWorkerFailure('pdf_processing_disabled')
    if os.name != 'posix':
        raise PDFWorkerFailure('pdf_resource_controls_unavailable')
    if sys.platform == 'darwin':
        try:
            subprocess.run(['/bin/ps','-A','-o','pgid=,rss='], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3, check=True)
        except (OSError, subprocess.SubprocessError):
            raise PDFWorkerFailure('pdf_memory_monitor_unavailable') from None
    process = subprocess.Popen([sys.executable, '-I', str(script), options], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
                               env={'LANG':'C.UTF-8'})
    stop, failed = threading.Event(), threading.Event()
    def kill():
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
    def monitor():
        while not stop.wait(.1):
            try:
                out=subprocess.run(['/bin/ps','-A','-o','pgid=,rss='],capture_output=True,
                                   timeout=3,check=True).stdout.decode('ascii')
                rss=sum(int(parts[1]) for line in out.splitlines()
                        if len(parts:=line.split())==2 and int(parts[0])==process.pid)
                if rss > MAX_WORKER_RSS_KIB: raise MemoryError
            except Exception:
                failed.set(); kill(); return
    thread = None
    if sys.platform == 'darwin':
        thread=threading.Thread(target=monitor,daemon=True);thread.start()
    try:
        output,_=process.communicate(body,timeout=timeout)
    except subprocess.TimeoutExpired:
        kill();process.communicate()
        raise PDFWorkerFailure('pdf_time_limit') from None
    finally:
        stop.set()
        if thread:thread.join(timeout=4)
    if failed.is_set(): raise PDFWorkerFailure('pdf_memory_limit_or_monitor_failure')
    if process.returncode: raise PDFWorkerFailure('pdf_worker_failed')
    return output
