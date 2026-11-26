"""Local CLI: provision per-device upload keys and time-bounded shifts."""
import argparse,os
from store import Store,ROOT
from queue_ingest import Queue,Reject

def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='command',required=True)
    a=sub.add_parser('register');a.add_argument('device');a.add_argument('--type',choices=['mobile','vehicle'],required=True);a.add_argument('--user',action='append',required=True);a.add_argument('--vehicle');a.add_argument('--expires')
    a=sub.add_parser('shift');a.add_argument('device');a.add_argument('user');a.add_argument('start');a.add_argument('end')
    a=sub.add_parser('revoke');a.add_argument('device')
    a=sub.add_parser('type-hint');a.add_argument('device');a.add_argument('kind',choices=['tksh','rq','cabinet','manhole','pole','unknown','none'])
    args=p.parse_args();q=Queue(Store(os.getenv('INFRAVISION_DATA',str(ROOT/'data'))))
    try:
        if args.command=='register':print(q.register(args.device,args.type,args.user,args.vehicle,args.expires))
        elif args.command=='shift':print(q.shift(args.device,args.user,args.start,args.end))
        elif args.command=='type-hint':q.set_type_hint(args.device,None if args.kind=='none' else args.kind);print('Type hint updated')
        else:print('Revoked keys:',q.revoke(args.device))
    except Reject as e:p.error(str(e))
if __name__=='__main__':main()
