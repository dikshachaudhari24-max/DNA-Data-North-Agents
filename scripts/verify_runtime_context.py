"""Read-only production Windows UIA inventory diagnostic."""
import argparse, json
from dna.services.desktop import inspect_runtime

def main():
    p=argparse.ArgumentParser(); p.add_argument('--pid',type=int,required=True); a=p.parse_args()
    print(json.dumps(inspect_runtime(a.pid),indent=2,ensure_ascii=False))
if __name__=='__main__': main()
