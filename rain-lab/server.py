#!/usr/bin/env python3
"""Rain Lab classroom server; Python 3.10+, standard library only."""
import argparse
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

SEATS = [f"{i:02d}" for i in range(1,18)]
DATA = Path.home() / ".rain-lab"
HTML = Path(__file__).resolve().with_name("index.html")
PREFIX = "/rain-lab/"
def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

@contextmanager
def db():
    conn = sqlite3.connect(DATA/"class.sqlite3", timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (seat TEXT PRIMARY KEY, hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, seat TEXT NOT NULL, csrf TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS runs (seq INTEGER PRIMARY KEY AUTOINCREMENT, seat TEXT NOT NULL, id TEXT NOT NULL, d INTEGER NOT NULL, r INTEGER NOT NULL, t INTEGER NOT NULL, pred TEXT NOT NULL, a REAL NOT NULL, b REAL NOT NULL, win TEXT NOT NULL, created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now')), UNIQUE(seat,id));
        CREATE TABLE IF NOT EXISTS conclusions (seat TEXT PRIMARY KEY, text TEXT NOT NULL);
        """)
        if not c.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            codes = [(s,secrets.token_urlsafe(9)) for s in SEATS]+[("teacher",secrets.token_urlsafe(18))]
            credentials=DATA/"credentials.txt"
            if credentials.exists():
                raise RuntimeError("Existing credentials file without accounts; check data folder before proceeding.")
            fd=os.open(credentials,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                for s,code in codes:
                    f.write(f"{s}: {code}\n")
            c.executemany("INSERT INTO accounts VALUES (?,?)",[(s,digest(code)) for s,code in codes])
        c.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
    os.chmod(DATA/"class.sqlite3",0o600)

def read_student(c,seat):
    rows=c.execute("SELECT id,d,r,t,pred,a,b,win,created FROM runs WHERE seat=? ORDER BY seq",(seat,)).fetchall()
    conclusion=c.execute("SELECT text FROM conclusions WHERE seat=?",(seat,)).fetchone()
    return {"records":[dict(r) for r in rows],"conclusion":conclusion[0] if conclusion else ""}

def run_values(d,r,t):
    def vol(diameter):
        return min(180,math.pi*(diameter/2)**2*r*t/36000)
    def rnd(n):
        return math.floor(n*10+0.5)/10
    a,b=rnd(vol(d)),rnd(3*vol(6))
    return a,b,"相同" if abs(a-b)<0.05 else "A" if a>b else "B"

class Handler(BaseHTTPRequestHandler):
    def reply(self,data,status=200,kind="application/json; charset=utf-8",headers=None):
        if not isinstance(data,bytes):
            data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        for k,v in (headers or {}).items():
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)
    def session(self):
        try:
            cookie=SimpleCookie()
            cookie.load(self.headers.get("Cookie",""))
            token=cookie["rainlab"].value
        except Exception:
            return None
        with db() as c:
            return c.execute("SELECT * FROM sessions WHERE token=? AND expires>?",(digest(token),int(time.time()))).fetchone()
    def is_local_teacher(self):
        return self.client_address[0] in ('127.0.0.1', '::1')
    def do_GET(self):
        path=urlsplit(self.path).path
        if path in ("/","/rain-lab"):
            return self.reply(b"",303,headers={"Location":PREFIX})
        if path in (PREFIX+"teacher",PREFIX+"teacher/"):
            if not self.is_local_teacher():
                return self.reply({"error":"Teacher access is restricted to the server computer"},403)
            if path.endswith("/"):
                return self.reply(b"",303,headers={"Location":PREFIX+"teacher"})
            return self.reply(HTML.read_bytes().replace(b'data-classroom="no"',b'data-classroom="yes"').replace(b'data-role="student"',b'data-role="teacher"'),kind="text/html; charset=utf-8")
        if path in (PREFIX,PREFIX+"index.html"):
            return self.reply(HTML.read_bytes().replace(b'data-classroom="no"',b'data-classroom="yes"'),kind="text/html; charset=utf-8")
        s=self.session()
        if s and s["seat"]=="teacher" and not self.is_local_teacher():
            return self.reply({"error":"Teacher access is restricted to the server computer"},403)
        if path==PREFIX+"api/session":
            return self.reply({"app":"rain-lab","account":s["seat"] if s else None,"csrf":s["csrf"] if s else ""})
        if not s:
            return self.reply({"error":"Login required"},401)
        if path==PREFIX+"api/mine" and s["seat"] in SEATS:
            with db() as c:
                return self.reply(read_student(c,s["seat"]))
        if path==PREFIX+"api/class" and s["seat"]=="teacher" and self.is_local_teacher():
            with db() as c:
                return self.reply({"students":{seat:read_student(c,seat) for seat in SEATS}})
        return self.reply({"error":"Not found or forbidden"},403)
    def do_POST(self):
        path=urlsplit(self.path).path
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=10000 or self.headers.get_content_type()!="application/json":
                raise ValueError()
            data=json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError()
        except (ValueError,UnicodeError):
            return self.reply({"error":"Invalid request"},400)
        if path in (PREFIX+"api/login",PREFIX+"api/teacher-login"):
            seat,code=data.get("account"),data.get("code")
            if path==PREFIX+"api/teacher-login":
                if not self.is_local_teacher() or seat!="teacher":
                    return self.reply({"error":"Forbidden"},403)
            elif seat not in SEATS:
                return self.reply({"error":"Forbidden"},403)
            if not isinstance(seat,str) or not isinstance(code,str) or len(code)>100:
                return self.reply({"error":"Invalid login"},400)
            previous=self.session()
            with db() as c:
                account=c.execute("SELECT hash FROM accounts WHERE seat=?",(seat,)).fetchone()
                if not account or not hmac.compare_digest(account[0],digest(code.strip())):
                    return self.reply({"error":"Invalid login"},401)
                if previous:
                    c.execute("DELETE FROM sessions WHERE token=?",(previous["token"],))
                token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(24)
                c.execute("INSERT INTO sessions VALUES (?,?,?,?)",(digest(token),seat,csrf,int(time.time())+43200))
            return self.reply({"account":seat,"csrf":csrf},headers={"Set-Cookie":f"rainlab={token}; Path={PREFIX}; HttpOnly; SameSite=Strict; Max-Age=43200"})
        s=self.session()
        if not s:
            return self.reply({"error":"Login required"},401)
        if not hmac.compare_digest(s["csrf"],self.headers.get("X-CSRF-Token","")):
            return self.reply({"error":"Invalid session"},403)
        if path==PREFIX+"api/logout":
            with db() as c:
                c.execute("DELETE FROM sessions WHERE token=?",(s["token"],))
            return self.reply({"ok":True},headers={"Set-Cookie":f"rainlab=; Path={PREFIX}; HttpOnly; SameSite=Strict; Max-Age=0"})
        seat=s["seat"]
        if seat not in SEATS:
            return self.reply({"error":"Forbidden"},403)
        if path==PREFIX+"api/record":
            d,r,t,pred,ident=(data.get(k) for k in ("d","r","t","pred","id"))
            if any(type(v) is not int for v in (d,r,t)) or not 8<=d<=16 or r not in (60,120,180) or t not in (30,60,120) or pred not in ("A","B") or not isinstance(ident,str) or not re.fullmatch("[a-zA-Z0-9-]{1,100}",ident):
                return self.reply({"error":"Invalid experiment"},400)
            a,b,win=run_values(d,r,t)
            with db() as c:
                c.execute("INSERT OR IGNORE INTO runs(seat,id,d,r,t,pred,a,b,win) VALUES (?,?,?,?,?,?,?,?,?)",(seat,ident,d,r,t,pred,a,b,win))
                result=read_student(c,seat)
            return self.reply(result)
        if path==PREFIX+"api/conclusion":
            value=data.get("text")
            if not isinstance(value,str) or not 1<=len(value.strip())<=500:
                return self.reply({"error":"Invalid conclusion"},400)
            with db() as c:
                if c.execute("SELECT COUNT(*) FROM runs WHERE seat=?",(seat,)).fetchone()[0]<3:
                    return self.reply({"error":"Complete three experiments first"},400)
                c.execute("INSERT INTO conclusions VALUES (?,?) ON CONFLICT(seat) DO UPDATE SET text=excluded.text",(seat,value.strip()))
            return self.reply({"ok":True})
        return self.reply({"error":"Forbidden"},403)

def main():
    global DATA
    p=argparse.ArgumentParser(description="雨水實驗室課堂伺服器")
    p.add_argument("--host",default="0.0.0.0")
    p.add_argument("--port",type=int,default=8000)
    p.add_argument("--data",type=Path,default=DATA)
    args=p.parse_args()
    DATA=args.data.expanduser().resolve()
    init()
    print("登入碼：",DATA/"credentials.txt")
    print(f"老師專用網址：http://127.0.0.1:{args.port}{PREFIX}teacher")
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1",9))
            print(f"iPad 網址：http://{sock.getsockname()[0]}:{args.port}{PREFIX}")
    except OSError:
        print("請查閱電腦的區域網絡 IPv4 位址。")
    print("只限可信任的校內區域網絡，HTTP 未加密。不要公開至互聯網。")
    with ThreadingHTTPServer((args.host,args.port),Handler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

if __name__=="__main__":
    main()
