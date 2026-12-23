"""Run synthetic checks only. No business prompt is accepted."""
from pathlib import Path
import argparse
from datetime import datetime, timezone
import json
import sys

ROOT=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/"v13"/"engine"))


def main():
    ap=argparse.ArgumentParser(description="Astra API 预检。只向 ASTRA_BASE_URL 发送合成测试，默认一次合成音频请求。")
    ap.add_argument("--save",action="store_true",help="在 receipts 目录保存不含网关地址、密钥和原始内容的摘要")
    ap.add_argument("--self-test",action="store_true",help="仅本地测试，使用公开数据与模拟服务，不读取公司配置")
    ap.add_argument("--fingerprint",action="store_true",help="音频通过后另取三条数字指纹")
    args=ap.parse_args()
    if args.self_test:
        import unittest
        suite=unittest.defaultTestLoader.loadTestsFromNames(["test_gateway","test_provider"])
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 2
    try:
        import gateway
        report=gateway.probe(fingerprint=args.fingerprint)
    except ImportError:
        report={"code":2,"reason":"missing_dependencies","backend_identity":"unknown"}
    now=datetime.now(timezone.utc)
    report["checked_at"]=now.isoformat()
    out=json.dumps(report,ensure_ascii=False,indent=2)
    if args.save:
        directory=ROOT/"receipts"
        directory.mkdir(exist_ok=True)
        path=directory/now.strftime("gateway-%Y%m%dT%H%M%S-%fZ.json")
        with path.open("x",encoding="utf-8") as f:f.write(out+"\n")
        print(path,file=sys.stderr)
    print(out)
    return report["code"]


if __name__=="__main__":sys.exit(main())
