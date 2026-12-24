# 参与开发 · Contributing

[中文](#中文) · [English](#english)

## 中文

提问题时请写明版本（`python3 -IB skills/yichen-research/scripts/run.py --version`）、系统、你说的话或运行的命令，以及看到的结果。不要贴密钥、登录信息和私人链接。涉及安全的问题按[安全说明](SECURITY.md)报告。

提交修改时：

1. **只改 `src/yichen_research/`。** `skills/yichen-research/src` 是用户安装到的副本，由脚本生成。改完 `src/` 或 `LICENSE` 后运行 `python3 -IB scripts/package_skill.py --sync-skill`，把两边一起提交。
2. **跑完全部测试。** `python3 -IB scripts/test_offline.py` 不联网，也不需要安装别的包。最低支持 Python 3.9。
3. **测试写在 `unittest.TestCase` 里。** 单独的函数不会被运行。需要文件时用临时文件，不要把读文件这一步换成假的。
4. **一个 PR 只改一件事**，写清楚怎么重现问题、改完怎么验证。

其他常用命令：

```sh
python3 -IB scripts/package_skill.py --check
python3 -IB skills/yichen-research/scripts/run.py matrix
python3 -IB scripts/package_skill.py work/build-1/yichen-research
python3 -IB work/build-1/yichen-research/scripts/run.py --version
```

第一条只检查两边是否一致。后两条另外打包一份给别的工具用，输出目录要事先不存在。发布前维护者单独运行 `python3 -IB scripts/check_public_contract.py`，它用独立安装包查看官网公开价表，并用公开样本匿名询价，不下单。

代码怎么分工见[架构说明](docs/architecture.md)，平台能力怎么验收见[验证说明](docs/verification.md)。

## English

When you report a problem, include the version (`python3 -IB skills/yichen-research/scripts/run.py --version`), your system, what you asked or ran, and what you saw. Leave out keys, sign-in details and private links. Report security issues as described in [Security](SECURITY.md).

When you send a change:

1. **Edit `src/yichen_research/` only.** `skills/yichen-research/src` is the copy that users install, and a script writes it. After you change `src/` or `LICENSE`, run `python3 -IB scripts/package_skill.py --sync-skill` and commit both.
2. **Run the whole test suite.** `python3 -IB scripts/test_offline.py` stays offline and needs no other packages. The oldest supported version is Python 3.9.
3. **Write tests inside a `unittest.TestCase`.** Module-level functions are never run. Use temporary files instead of replacing the file read with a fake.
4. **Change one thing per pull request.** Explain how to reproduce the problem and how you checked the fix.

Other useful commands:

```sh
python3 -IB scripts/package_skill.py --check
python3 -IB skills/yichen-research/scripts/run.py matrix
python3 -IB scripts/package_skill.py work/build-1/yichen-research
python3 -IB work/build-1/yichen-research/scripts/run.py --version
```

The first one only checks that both copies match. The last two build a separate copy for another tool, and the destination must not exist yet. Before a release the maintainer also runs `python3 -IB scripts/check_public_contract.py`. It checks the packaged CLI against live, anonymous SocialBatchAPI rates and sample quotes, and submits no orders.

See [architecture](docs/architecture.md) and [verification](docs/verification.md) for how the code is organized and how platform coverage is checked (both in Chinese).
