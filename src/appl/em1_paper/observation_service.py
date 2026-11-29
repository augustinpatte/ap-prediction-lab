"""Shared, transport-aware observation handling for paper research.

WebSocket reconstruction is diagnostic: no documented sequence numbers exist,
so non-atomic REST comparisons cannot prove complete stream continuity. Only
independently validated REST books are offered for the REST execution protocol.
"""
from __future__ import annotations

from appl.em1_paper.public import validate_book
from appl.ingestion.ws import process_frame
from appl.v31.stream import StreamProcessor


class ObservationService:
    def __init__(self):
        self.stream=StreamProcessor()
        self.frames=0
        self.rest_valid=0
        self.rest_invalid=0
        self.reconciliations=0

    def on_ws_frame(self, raw, wall_ms, mono_ns):
        records=process_frame(self.stream,raw,wall_ms,mono_ns)
        self.frames+=1
        for record in records:
            record['protocol']='WS-DIAGNOSTIC'
            record['execution_eligible']=False
            record['gap_detection']='incomplete: no documented sequence number'
        return records

    def on_reconnect(self):
        self.stream.on_reconnect()

    def heartbeat_stale(self, mono_ns):
        return self.stream.heartbeat_stale(mono_ns)

    def rest_book(self, raw, token, condition, started, received):
        book,error=validate_book(raw,token,condition,started,received)
        if book:
            book['protocol']='REST-SNAPSHOT-DIAGNOSTIC'
            self.rest_valid+=1
        else:
            self.rest_invalid+=1
        return book,error

    def compare_nonatomic(self, asset, book):
        result=self.stream.reconcile(asset,book['bids'],book['asks'])
        # Messages can be buffered in flight; the REST response cannot prove
        # an atomic handoff to the stream. Keep WS state invalidated.
        self.stream.assets[asset].needs_reconcile=True
        self.reconciliations+=1
        return {**result,'non_atomic':True,'stream_execution_eligible':False}

    def checkpoint(self):
        return {'frames':self.frames,'rest_valid':self.rest_valid,'rest_invalid':self.rest_invalid,
                'reconciliations':self.reconciliations,'stream_counters':dict(self.stream.counters),
                'ws_execution_eligible':False,'known_gaps_only':True}
