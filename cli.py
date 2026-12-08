# cli.py — product command triggers for canonical broker operations (Q9/Q31/Q52); depends on adapters/, broker.py, errors.py.
"""Expose implemented Cassette operations without a second lifecycle or writer."""

import argparse
import asyncio
import getpass
import json
from pathlib import Path
import sys
import uuid

from adapters import NamedAdapter
from broker import CanonicalBroker
from errors import CassetteError


async def _download(broker, request, *, qualification_only=False, header_only=False, header_json_bytes=None):
    operation_id = broker.operation_id(request)
    task = asyncio.create_task(broker.start_download(request, qualification_only=qualification_only,
                                                    header_only=header_only, header_json_bytes=header_json_bytes))
    seen = 0
    latest_progress = {}
    while True:
        await asyncio.sleep(.1)
        result = await task if task.done() else None
        events = broker.events(operation_id)
        status = result if result is not None else broker.status(operation_id)
        payloads = [event['payload'] for event in events[seen:]]
        payloads.append(status.get('result', {}).get('transfer_progress', {}))
        for payload in payloads:
            if 'source_qualification' in payload:
                print('Drive check: ' + payload['source_qualification']['status'], file=sys.stderr, flush=True)
            if 'received_bytes' in payload:
                progress = (payload['received_bytes'], payload['verified_bytes'])
                if progress == latest_progress.get(payload['artifact']):
                    continue
                latest_progress[payload['artifact']] = progress
                print(f"{payload['artifact']}: received {payload['received_bytes']} bytes; "
                      f"readback verified {payload['verified_bytes']} bytes; checkpoint saved.", file=sys.stderr, flush=True)
        seen = len(events)
        if result is not None:
            if result['state'] == 'SUCCEEDED':
                print(f"Download verified: {result['result']['verified_bytes']} bytes; all file digests match.",
                      file=sys.stderr, flush=True)
            return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog='cassette')
    parser.add_argument('--state', type=Path,
                        default=Path.home() / 'Library/Application Support/Cassette')
    commands = parser.add_subparsers(dest='command', required=True)
    models = commands.add_parser('models', help='Search a model source; no model bytes are downloaded.')
    models.add_argument('--source', choices=['huggingface', 'ollama'], default='huggingface')
    models.add_argument('--endpoint', default='https://huggingface.co')
    models.add_argument('--query', default='')
    models.add_argument('--limit', type=int, default=20)
    models.add_argument('--cursor')
    models.add_argument('--connection')
    connect = commands.add_parser('connect', help='Use public access, a masked read token, or an existing Ollama login.')
    connect.add_argument('--source', choices=['huggingface', 'ollama'], required=True)
    connect.add_argument('--endpoint')
    mode = connect.add_mutually_exclusive_group(required=True)
    mode.add_argument('--public', action='store_true')
    mode.add_argument('--token', action='store_true')
    mode.add_argument('--existing-login', action='store_true', help='Reuse the current Ollama account without a new login.')
    select = commands.add_parser('select-model', help='Freeze a model revision and recheck source access.')
    select.add_argument('--connection', required=True)
    select.add_argument('--model', required=True)
    select.add_argument('--revision')
    select.add_argument('--license-acceptance-ref')
    select.add_argument('--preparation', type=Path, help='JSON references to completed preparation and geometry qualification requests.')
    dataset = commands.add_parser('select-dataset', help='Freeze exact dataset files and recheck source access without reading their payload.')
    dataset.add_argument('--connection', required=True)
    dataset.add_argument('--dataset', required=True)
    dataset.add_argument('--revision', required=True)
    dataset.add_argument('--file', action='append', required=True, help='Select one exact file; repeat for every required file.')
    dataset.add_argument('--license-acceptance-ref')
    composition = commands.add_parser('qualify-composition', help='Measure byte preparation from a verified download on its selected drive.')
    composition.add_argument('--acquisition', required=True, help='Completed acquisition operation ID.')
    composition.add_argument('--recipe', type=Path, required=True, help='Bounded JSON byte recipe for the verified input.')
    drives = commands.add_parser('drives', help='List mounted APFS drives and observed access.')
    drive = commands.add_parser('select-drive', help='Select a drive and record the content Cassette must preserve.')
    drive.add_argument('--volume', required=True, help='APFS volume UUID from drives.')
    drive.add_argument('--folder', default='Cassette')
    drive.add_argument('--cartridge-uuid')
    go = commands.add_parser('go', help='Start the selected download; first establish durable drive access.')
    qualify = commands.add_parser('qualify', help='Measure the selected download path without starting or continuing payload transfer.')
    qualify.add_argument('--headers', action='store_true', help='Measure the bounded header path instead of full acquisition.')
    headers = commands.add_parser('headers', help='Save and inspect qualified source headers without downloading tensors.')
    for command in (qualify, headers):
        command.add_argument('--header-json-bytes', action='append', metavar='PATH=N',
                             help='Declare exact JSON header bytes, excluding its eight-byte prefix; repeat per artifact.')
    for command in (go, qualify, headers):
        source = command.add_mutually_exclusive_group(required=True)
        source.add_argument('--source-selection', '--model-selection', dest='model_selection')
        if command is qualify:
            source.add_argument('--operation-plan', type=Path, help='Measure frozen byte geometry with no resolved source or payload access.')
        command.add_argument('--drive-selection', required=True)
    prepare = commands.add_parser('prepare', help='Publish the selected model on the selected drive so it can be run.')
    prepare.add_argument('--source-selection', '--model-selection', dest='model_selection', required=True)
    prepare.add_argument('--drive-selection', required=True)
    prepare.add_argument('--acquisition', help='Completed download operation whose verified files are reused.')
    ask = commands.add_parser('ask', help='Ask the model published on the selected drive one question.')
    ask.add_argument('--drive-selection', required=True)
    ask.add_argument('--prompt', required=True)
    ask.add_argument('--max-tokens', type=int, default=64)
    train = commands.add_parser('train', help='Fine-tune the model published on the selected drive; the same key resumes.')
    train.add_argument('--drive-selection', required=True)
    train.add_argument('--dataset', type=Path, required=True,
                       help='JSON Lines file on the drive: instruction, optional context, and response per line.')
    train.add_argument('--examples', type=int, default=250)
    train.add_argument('--max-tokens', type=int, default=384)
    train.add_argument('--layers', type=int, default=4, help='Adapt the feed-forward output of this many final layers.')
    train.add_argument('--rank', type=int, default=8)
    train.add_argument('--learning-rate', type=float, default=0.3)
    train.add_argument('--epochs', type=int, default=1)
    train.add_argument('--seed', type=int, default=20261206)
    for command in (prepare, ask, train):
        command.add_argument('--key', default=None, help='Reuse this key to reconcile the same operation.')
    serve = commands.add_parser('serve', help='Offer the model published on the selected drive to a client program on this Mac.')
    serve.add_argument('--drive-selection', required=True)
    serve.add_argument('--client', choices=['codex', 'custom', 'hermes', 'ollama', 'openclaw'], required=True)
    serve.add_argument('--surface', help='Client protocol surface; the client default is used when omitted.')
    serve.add_argument('--port', type=int, default=0)
    serve.add_argument('--name', help='Model name the client will use instead of the long identity.')
    remount = commands.add_parser('watch-remount', help='Wait for physical reconnection and verify the held drive.')
    remount.add_argument('operation_id')
    remount.add_argument('--reconnected', action='store_true',
                         help='Report a completed physical reconnect and verify the saved drive data now.')
    for command in (models, connect, select, dataset, composition, drives, drive, go, qualify, headers, remount):
        command.add_argument('--key', default=None, help='Reuse this key to reconcile the same operation.')
    status = commands.add_parser('status', help='Read a recorded operation.')
    status.add_argument('operation_id')
    args = parser.parse_args(argv)
    broker = None
    try:
        broker = CanonicalBroker(args.state / 'operations')
        request = {'protocol_version': '1', 'idempotency_key': getattr(args, 'key', None) or str(uuid.uuid4())}
        if args.command == 'models':
            discovery = {key: getattr(args, key) for key in ('source', 'endpoint', 'query', 'limit', 'cursor')}
            if args.connection:
                connection = broker.status(args.connection).get('result', {})
                discovery.update(source=connection.get('source'), endpoint=connection.get('endpoint'),
                                 connection_id=args.connection)
            request.update(operation='source.discover', target=discovery['source'], arguments={'discovery': discovery})
            result = asyncio.run(broker.discover_models(request))
        elif args.command == 'connect':
            endpoint = args.endpoint or {'huggingface': 'https://huggingface.co', 'ollama': 'https://registry.ollama.ai'}[args.source]
            request.update(operation='source.connect', target=args.source, arguments={'connection': {
                'source': args.source, 'endpoint': endpoint,
                'mode': 'existing' if args.existing_login else 'token' if args.token else 'public',
                'credential_ref': None}})
            token = None
            if args.token:
                if not sys.stdin.isatty():
                    parser.error('masked token input requires an interactive terminal')
                token = getpass.getpass('Read token (stored in macOS Keychain): ')
            result = asyncio.run(broker.connect_source(request, token=token))
        elif args.command in {'select-model', 'select-dataset'}:
            locator = args.model if args.command == 'select-model' else args.dataset
            selection = {'connection_id': args.connection, 'locator': locator, 'revision': args.revision,
                         'license_acceptance_ref': args.license_acceptance_ref}
            if args.command == 'select-dataset':
                selection['artifact_selector'] = {'dataset_paths': sorted(args.file)}
            elif args.preparation is not None:
                selection['preparation'] = broker.read_operation_plan(args.preparation)
            request.update(operation='source.select', target=locator, arguments={'selection': selection})
            result = asyncio.run(broker.select_source(request))
        elif args.command == 'drives':
            request.update(operation='drive.discover', target='mounted-apfs', arguments={})
            result = asyncio.run(broker.discover_drives(request))
        elif args.command == 'select-drive':
            request.update(operation='drive.select', target=args.volume, arguments={'drive': {
                'volume_uuid': args.volume, 'folder': args.folder, 'cartridge_uuid': args.cartridge_uuid}})
            print('Recording the existing files on the selected drive before Cassette writes.', file=sys.stderr, flush=True)
            result = asyncio.run(broker.select_drive(request))
        elif args.command == 'qualify-composition':
            request.update(operation='source.compose', target=args.acquisition, arguments={'composition': {
                'acquisition_operation_id': args.acquisition, 'recipe': broker.read_operation_plan(args.recipe)}})
            print('Measuring byte preparation on the verified download\'s selected drive.', file=sys.stderr, flush=True)
            result = asyncio.run(broker.qualify_composition(request))
            qualification = result['source_qualification']
            if qualification['status'] == 'PASS':
                print('Composition drive check passed.', file=sys.stderr, flush=True)
            elif 'error' in qualification:
                error = qualification['error']
                print(f"Composition drive check failed: {error['code']}: {error['detail']}", file=sys.stderr, flush=True)
            print(json.dumps(result, sort_keys=True))
            return 0 if qualification['status'] == 'PASS' else 2 if result['operation']['state'] == 'PAUSED' else 1
        elif args.command in {'go', 'qualify', 'headers'}:
            request.update(operation='acquire', target=args.drive_selection, arguments={'acquisition': {
                'drive_selection_id': args.drive_selection}})
            if getattr(args, 'operation_plan', None) is not None:
                request['arguments']['acquisition']['operation_geometry'] = broker.read_operation_plan(args.operation_plan)
            else:
                request['arguments']['acquisition']['model_selection_id'] = args.model_selection
            message = ('Checking the selected drive and measuring unresolved operation geometry.'
                       if getattr(args, 'operation_plan', None) is not None
                       else 'Checking the selected source and creating the durable Cassette folder.')
            print(message, file=sys.stderr, flush=True)
            result = asyncio.run(_download(broker, request, qualification_only=args.command == 'qualify',
                                          header_only=args.command == 'headers' or getattr(args, 'headers', False),
                                          header_json_bytes=getattr(args, 'header_json_bytes', None)))
            if result['state'] == 'PAUSED':
                pause_error = broker.events(result['operation_id'])[-1]['payload'].get('error')
                if pause_error:
                    advice = ('Go remains available with the same selections and key.'
                              if args.command == 'headers' and pause_error['retryability'] == 'terminal'
                              else f'Retry {args.command} with the same key.')
                    print(f"{args.command.capitalize()} paused: {pause_error['code']}: {pause_error['detail']}. {advice}", file=sys.stderr)
                elif args.command == 'headers' and any('source_headers' in event['payload']
                                                       for event in broker.events(result['operation_id'])):
                    print('Headers saved. Full download verification is separate.', file=sys.stderr)
                elif args.command == 'qualify' and any(
                        event['payload'].get('source_qualification', {}).get('status') == 'PASS'
                        for event in broker.events(result['operation_id'])):
                    print('Drive check passed. Download remains paused.', file=sys.stderr)
                else:
                    print('Go paused at the physical drive qualification boundary. Model bytes have not been downloaded. '
                          f"Run watch-remount {result['operation_id']}, unplug and replug the drive, then rerun go "
                          f"with --key {request['idempotency_key']}.", file=sys.stderr)
        elif args.command == 'prepare':
            preparation = {'model_selection_id': args.model_selection, 'drive_selection_id': args.drive_selection}
            if args.acquisition:
                preparation['acquisition_operation_id'] = args.acquisition
            request.update(operation='prepare', target=args.model_selection, arguments={'preparation': preparation})
            print('Verifying the model files and publishing the model on the drive.', file=sys.stderr, flush=True)
            result = asyncio.run(broker.prepare_selected(request))
        elif args.command == 'ask':
            request.update(operation='run', target=args.drive_selection, arguments={
                'drive_selection_id': args.drive_selection, 'messages': [{'role': 'user', 'content': args.prompt}],
                'tools': [], 'seed': 0, 'temperature': 0.0, 'max_tokens': args.max_tokens})
            result = asyncio.run(broker.ask_selected(request))
            if result['state'] == 'SUCCEEDED':
                print(result['result']['text'], file=sys.stderr, flush=True)
        elif args.command == 'train':
            request.update(operation='train', target=args.drive_selection, arguments={'training': {
                'drive_selection_id': args.drive_selection, 'dataset': str(args.dataset.resolve()),
                **{key: getattr(args, key) for key in ('examples', 'max_tokens', 'layers', 'rank', 'learning_rate',
                                                       'epochs', 'seed')}}})
            print(f"Training on the drive; rerun with --key {request['idempotency_key']} to resume.", file=sys.stderr, flush=True)
            result = asyncio.run(broker.train_selected(request))
        elif args.command == 'serve':
            async def serve():
                cartridge, profile, owner, refs = await broker.serve_context(args.drive_selection)
                adapter = NamedAdapter(args.client, server_contract=True)
                server = await adapter.listen(broker, cartridge, profile, owner, surface=args.surface, port=args.port,
                                              name=args.name)
                print(json.dumps({'listening': 'http://127.0.0.1:%d' % server.sockets[0].getsockname()[1],
                                  'client': args.client, 'model': args.name or refs[0]}), flush=True)
                async with server:
                    await server.serve_forever()
            asyncio.run(serve())
            return 0
        elif args.command == 'watch-remount':
            request.update(operation='drive.remount', target=args.operation_id, arguments={'context_ref': args.operation_id})
            if args.reconnected:
                request['arguments']['reconnect_confirmed'] = True
            print('Verifying the reconnected drive.' if args.reconnected else
                  'Waiting for the selected drive to disconnect and reconnect.', file=sys.stderr, flush=True)
            result = asyncio.run(broker.watch_drive_remount(request))
        else:
            result = broker.status(args.operation_id)
        print(json.dumps(result, sort_keys=True))
        return {'SUCCEEDED': 0, 'PAUSED': 2}.get(result['state'], 1)
    except CassetteError as error:
        print(json.dumps({'error': error.payload()}, sort_keys=True))
        return 1
    finally:
        if broker is not None:
            broker.close()


if __name__ == '__main__':
    raise SystemExit(main())
