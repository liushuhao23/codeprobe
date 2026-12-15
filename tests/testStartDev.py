"""在隔离夹具中验证一键启动流程，不操作真实数据库或容器。"""

import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from unittest import TestCase


fakeCommand = r'''#!/usr/bin/env python3
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

root = Path(os.environ["DEV_TEST_ROOT"])
name = Path(sys.argv[0]).name
args = sys.argv[1:]

def record(event):
    """记录替身收到的调用，不访问真实服务。"""
    with (root / "events").open("a") as log:
        log.write(event + "\n")

def stayRunning(label):
    """模拟开发进程，并记录被脚本终止的时机。"""
    def stop(signum, frame):
        """记下收到的停止信号。"""
        record(label + " stopped")
        sys.exit(0)

    if label == "make worker" and (root / "workerIgnoresTerm").exists():
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        (root / "workerPid").write_text(str(os.getpid()))
    else:
        signal.signal(signal.SIGTERM, stop)
    record(label + " started")
    while True:
        time.sleep(0.1)

if args[:1] == ["worker"]:
    stayRunning(args[1] + " worker")
elif name == "docker":
    record("docker " + " ".join(args))
    if args == ["--context", "desktop-linux", "info"]:
        sys.exit(0 if (root / "dockerReady").exists() else 1)
    if args[:2] == ["desktop", "start"]:
        (root / "dockerReady").touch()
    elif args[2] == "compose":
        if not (root / "dockerReady").exists() or args[-1] != "postgres":
            sys.exit(2)
    else:
        sys.exit(2)
elif name in ("make", "npm"):
    if name == "make" and (
        os.environ.get("UV_NO_SYNC") != "1" or os.environ.get("UV_PYTHON_DOWNLOADS") != "never"
    ):
        sys.exit(2)
    if name == "npm" and (root / "frontendFails").exists():
        while "make worker started" not in (root / "events").read_text():
            time.sleep(0.05)
        sys.exit(2)
    subprocess.Popen([sys.executable, __file__, "worker", name])
    stayRunning(name)
elif name == "lsof":
    sys.exit(0 if (root / "portOccupied").exists() else 1)
elif name == "curl":
    events = (root / "events").read_text()
    if all(marker in events for marker in ("make worker started", "npm worker started")):
        print('{"ready":true}')
    else:
        sys.exit(1)
'''


class StartDevTests(TestCase):
    """验证冷启动、复用已启动的 Docker、清理进程及端口冲突。"""

    def setUp(self):
        """创建最小工程和命令替身，原项目保持不变。"""
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.logPath = self.root / "output"
        self.eventPath = self.root / "events"
        (self.root / "backend").mkdir()
        (self.root / "backend/.env").touch()
        self.uvicornPath = self.root / "backend/.venv/bin/uvicorn"
        self.uvicornPath.parent.mkdir(parents=True)
        self.uvicornPath.touch(mode=0o755)
        vitePath = self.root / "frontend/node_modules/.bin/vite"
        vitePath.parent.mkdir(parents=True)
        vitePath.touch(mode=0o755)
        shutil.copy2(Path(__file__).resolve().parents[1] / "startDev.sh", self.root / "startDev.sh")
        shim = self.root / "fakeCommand.py"
        shim.write_text(fakeCommand)
        shim.chmod(0o755)
        tools = self.root / "bin"
        tools.mkdir()
        for name in ("docker", "make", "uv", "node", "npm", "curl", "lsof"):
            (tools / name).symlink_to(shim)
        self.eventPath.touch()
        self.env = {**os.environ, "DEV_TEST_ROOT": str(self.root), "PATH": f"{tools}:{os.environ['PATH']}"}
        for key in ("UV_NO_SYNC", "UV_PYTHON_DOWNLOADS"):
            self.env.pop(key, None)

    def start(self):
        """从工程之外执行脚本以验证路径解析，并保留日志。"""
        output = self.logPath.open("w")
        self.addCleanup(output.close)
        process = subprocess.Popen(
            [str(self.root / "startDev.sh")], cwd=self.root.parent, env=self.env,
            stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
        )
        self.addCleanup(self.stopIfRunning, process)
        return process

    def stopIfRunning(self, process):
        """测试失败时也请求脚本清理其子进程。"""
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=8)

    def waitForText(self, path, expected):
        """等待真实进程事件，不用固定休眠猜测是否已完成。"""
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if expected in path.read_text():
                return
            time.sleep(0.05)
        self.fail(f"未看到：{expected}；日志：{path.read_text()}")

    def testColdStartAndInterrupt(self):
        """Docker 关闭时先启动它，随后验证中断能停止两个进程组。"""
        process = self.start()
        self.waitForText(self.logPath, "开发环境已就绪")
        events = self.eventPath.read_text()
        self.assertLess(events.index("docker desktop start"), events.index("compose -f"))
        self.assertIn("up -d --wait --wait-timeout 90 postgres", events)
        self.assertLess(events.index("compose -f"), events.index("make started"))
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=8), 130)
        for name in ("make", "npm"):
            self.waitForText(self.eventPath, f"{name} stopped")
            self.waitForText(self.eventPath, f"{name} worker stopped")
        self.assertNotIn("docker desktop stop", self.eventPath.read_text())

    def testWarmStartReusesDocker(self):
        """Docker 已就绪时不再启动 Docker Desktop。"""
        (self.root / "dockerReady").touch()
        process = self.start()
        self.waitForText(self.logPath, "开发环境已就绪")
        self.assertNotIn("docker desktop start", self.eventPath.read_text())
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=8), 143)

    def testFrontendFailureStopsBackend(self):
        """前端抢占端口或异常退出时，脚本会回收已启动的后端。"""
        (self.root / "dockerReady").touch()
        (self.root / "frontendFails").touch()
        process = self.start()
        self.assertEqual(process.wait(timeout=8), 1)
        self.assertIn("前端已退出", self.logPath.read_text())
        self.waitForText(self.eventPath, "make worker stopped")

    def testOccupiedPortLeavesDockerUntouched(self):
        """端口被现有服务占用时，脚本不会启动 Docker 或结束别人的服务。"""
        (self.root / "portOccupied").touch()
        process = self.start()
        self.assertEqual(process.wait(timeout=8), 1)
        self.assertIn("端口 8000 已被占用", self.logPath.read_text())
        self.assertEqual(self.eventPath.read_text(), "")

    def testMissingBackendDependenciesLeavesDockerUntouched(self):
        """缺少依赖时给出准备指引，不启动任何服务。"""
        self.uvicornPath.unlink()
        process = self.start()
        self.assertEqual(process.wait(timeout=8), 1)
        self.assertIn("后端依赖未安装", self.logPath.read_text())
        self.assertEqual(self.eventPath.read_text(), "")

    def testInterruptStopsWorkerThatIgnoresTerm(self):
        """忽略优雅停止信号的重载子进程也不会残留。"""
        (self.root / "workerIgnoresTerm").touch()
        process = self.start()
        self.waitForText(self.logPath, "开发环境已就绪")
        workerPid = int((self.root / "workerPid").read_text())
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=8), 130)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                os.kill(workerPid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail("忽略 TERM 的后端重载子进程仍存活。")
