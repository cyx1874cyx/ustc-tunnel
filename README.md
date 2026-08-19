# ustc-tunnel — 校外访问 USTC LLM API（SSH 隧道方案）

> Access USTC's campus-only LLM Token API (llm.ustc.edu.cn) from outside the campus, via an SSH tunnel through a campus VM.
> 基于 ustcnic/ai 仓库 `shares/zikangxu` 教程改造，并在真实环境连续运行 22 分钟+ 验证稳定。

## 原理

USTC Token-API 只允许校内 IP 访问。用一台**校内可达、校外可 SSH** 的虚拟机作中转：

```
校外电脑(WSL/Linux/Mac/Windows)
  └─ systemd 隧道(本地 127.0.0.1:4000)
      └─ SSH 加密 → 校内虚拟机(Vlab)
          └─ proxy-server.py(只监听 127.0.0.1, 持有真实 Token)
              └─ https://api.llm.ustc.edu.cn(仅校内可达)
```

客户端只需要把 `base_url` 指向 `http://127.0.0.1:4000`（OpenAI 协议加 `/v1`），
API key 随便填占位符，真实 Token 只存在虚拟机 `.env` 里。

## 相比官方教程的改进

- ✅ **Token 不写死**：走 `.env`（权限 600），换 key 一条命令搞定
- ✅ **多 Token 轮询**：USTC 每 key 有限流（约 20 RPM），多 key 分摊提速
- ✅ **只监听 127.0.0.1**：内网其他机器无法蹭用你的额度
- ✅ **修掉"每 90 秒掉线"的 bug**：expect 登录后无限等待，不再被静默误杀
- ✅ **密码不泄露**：发送凭据期间 `log_user 0` 关闭回显
- ✅ **systemd 常驻**：开机自启、断线 2 秒自动重连

## 文件

| 文件 | 放哪 | 作用 |
|---|---|---|
| `proxy-server.py` | 校内虚拟机 | 反代 + 多 key 轮询，仅监听 127.0.0.1 |
| `vm-setup.sh` | 校内虚拟机 | 一键建 venv、装依赖、写 .env、启动、自检 |
| `ustc-tunnel.sh` | 校外电脑 | expect 自动登录 vlab 并保持隧道 |
| `ustc-tunnel.service` | 校外电脑 | systemd 常驻服务模板 |

## 部署

### 一、校内虚拟机

```bash
# 1) 上传仓库
scp -r ustc-tunnel ubuntu@你的虚拟机:~/        # 换成你的实际 VM
ssh ubuntu@你的虚拟机
cd ~/ustc-tunnel

# 2) 一键部署（多个 Token 用空格分隔；key 自己输，别外传）
bash -c 'chmod +x vm-setup.sh'
./vm-setup.sh sk-xxx1 [sk-xxx2 sk-xxx3...]
# 看到 "HTTP 200" 即代理就绪
```

### 二、校外电脑（WSL/Linux）

```bash
# 1) 免密 + 主机别名
ssh-copy-id ubuntu@vlab.ustc.edu.cn    # 提示时输入学号/密码
# 编辑 ~/.ssh/config 追加：
#   Host ustc-vm
#       HostName vlab.ustc.edu.cn
#       User ubuntu
#       UpdateHostKeys no
#       ServerAliveInterval 15
#       ServerAliveCountMax 2

# 2) 隧道常驻
sudo apt install -y expect
nano ~/.vlab-credentials    # 第一行学号，第二行密码
chmod 600 ~/.vlab-credentials

sudo cp ustc-tunnel/ustc-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ustc-tunnel
systemctl status ustc-tunnel   # active (running) = 好了
```

### 三、验证

```bash
curl -s http://127.0.0.1:4000/v1/chat/completions \
  -H "Content-Type: application/json" -H "Authorization: Bearer sk-any" \
  -d '{"model":"deepseek-v4-flash-ascend","messages":[{"role":"user","content":"hi"}]}'
```

返回 JSON 即全链路打通。

## 客户端接入

统一指向 `http://127.0.0.1:4000`，key 占位即可：

- OpenAI SDK：`base_url="http://127.0.0.1:4000/v1"`
- Claude Code：`ANTHROPIC_BASE_URL=http://127.0.0.1:4000`
- 任意 GUI：填上面的地址 + 占位 key

## 常见坑（全部已在本仓库修复）

| 报错 | 原因 → 解决 |
|---|---|
| `client_global_hostkeys_prove_confirm: server gave bad signature` | vlab 网关不兼容新版 OpenSSH → 加 `-o UpdateHostKeys=no` |
| 跑 ~1 分钟就掉线 | expect 超时误杀 → 本仓库已无限等待 |
| journal 里有明文密码 | pty 回显 → 已 `log_user 0` |
| 校内别人能用你的东西 | 代理绑 0.0.0.0 → 已改绑 127.0.0.1 |

## 安全提示

- Token 只在虚拟机 `.env`（600 权限），校外与日志里都没有明文（除正常报错）
- 遵守学校 API 使用条款，勿公开分享 Token，勿超量刷接口

## License

MIT
