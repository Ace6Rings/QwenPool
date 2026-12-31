# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Local, opt-in, token-free configuration export and one-shot harness launch."""
from __future__ import annotations
import argparse,getpass,json,os,re,subprocess,sys,warnings
from pathlib import Path

class OnboardingError(ValueError):pass

def config_for_models(models,port):
    """Create only a V2 provider fragment; never accepts a bearer."""
    if type(port) is not int or not 1<=port<=65535:raise OnboardingError("Invalid caller port")
    result={}
    for alias,info in sorted(models.items()):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}",alias):continue
        context=info.get("context",0);output=info.get("max_tokens",0)
        if type(context)is not int or type(output)is not int or context<4096 or output<1:continue
        output=min(output,info.get("default_output",512),context-1)
        if output<1:continue
        result[alias]={"modelID":"qwenpool/"+alias,"name":"Qwen Pool · "+alias,"limit":{"context":context,"output":output},"capabilities":{"tools":bool(info.get("tools")) and not (alias=="bulk" or alias.startswith("bulk."))}}
    return {"$schema":"https://opencode.ai/config.json","providers":{"qwenpool":{"env":["QWEN_POOL_CALLER_KEY"],"package":"@opencode/ai/providers/openai-compatible","settings":{"baseURL":f"http://127.0.0.1:{port}/v1"},"models":result}}}

def validate_executable(program,args):
    p=Path(program)
    if not p.is_absolute() or not p.is_file():raise OnboardingError("Choose an existing absolute trusted executable path")
    if os.name=="nt" and p.suffix.lower()!=".exe":raise OnboardingError("On Windows select a native .exe, not a script or batch file")
    if os.name!="nt" and not os.access(p,os.X_OK):raise OnboardingError("Choose an executable file")
    if not isinstance(args,list) or not all(isinstance(x,str) and "\0" not in x for x in args):raise OnboardingError("Invalid argument list")
    return p

def launch_harness(program,args,token,approved=False,runner=subprocess.run):
    """One explicit local process; no shell, no persistent credential."""
    if approved is not True:raise OnboardingError("Launch cancelled")
    p=validate_executable(program,args)
    if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):raise OnboardingError("Invalid individual caller token")
    if any(token in value for value in [str(p),*args]):raise OnboardingError("Caller token must not appear in command arguments")
    # Local explicitly selected harness inherits current environment as usual.
    # The new caller bearer itself is added to only that child environment.
    env=os.environ.copy();env["QWEN_POOL_CALLER_KEY"]=token
    try:return runner([str(p),*args],shell=False,env=env,check=False).returncode
    except OSError:raise OnboardingError("Could not launch the selected harness") from None
    finally:env.pop("QWEN_POOL_CALLER_KEY",None)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--program",required=True,help="Absolute trusted executable, e.g. OpenCode native executable")
    p.add_argument("--dry-run",action="store_true")
    p.add_argument("args",nargs=argparse.REMAINDER)
    a=p.parse_args(argv);args=a.args[1:] if a.args and a.args[0]=="--" else a.args
    try:
        validate_executable(a.program,args)
        if a.dry_run:
            print("Would launch selected local executable with "+str(len(args))+" argument(s) and a one-shot QWEN_POOL_CALLER_KEY environment variable. No secret or configuration is read or written.");return 0
        if not sys.stdin.isatty() or not sys.stderr.isatty():raise OnboardingError("Use an interactive terminal for hidden token entry")
        print("Only launch a trusted harness from the intended project. It and subprocesses can read its environment. This is not an OS secret vault. No command or token is saved by Qwen Pool.")
        if input("Type LAUNCH to approve this local process: ")!="LAUNCH":
            print("Cancelled.");return 2
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            token=getpass.getpass("Individual Qwen Pool caller token: ")
        try:return launch_harness(a.program,args,token,approved=True)
        finally:token=None
    except (OnboardingError,EOFError,KeyboardInterrupt,getpass.GetPassWarning) as e:
        print(str(e) if isinstance(e,OnboardingError) else "Cancelled.",file=sys.stderr);return 2

if __name__=="__main__":raise SystemExit(main())
