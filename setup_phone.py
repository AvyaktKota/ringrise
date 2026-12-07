"""
One-time phone setup (safe to re-run). Creates or updates, in LiveKit:
  telnyx-out     outbound trunk: the agent calls you through your Telnyx login
  telnyx-in      inbound trunk: calls to the agent's number, from MY_PHONE only
  ringrise-inbound dispatch rule: each incoming call starts the agent

Run it from the Actions tab: "Phone setup (one time)". It reads these secrets:
LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, TELNYX_SIP_USER,
TELNYX_SIP_PASSWORD, AGENT_NUMBER. It prints only the trunk ID, never the login.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys

from livekit import api

TRUNK_NAME = "telnyx-out"
IN_TRUNK_NAME = "telnyx-in"
RULE_NAME = "ringrise-inbound"
AGENT_NAME = "ringrise"
E164 = re.compile(r"^\+1\d{10}$")


async def main() -> int:
    missing = [
        k
        for k in ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "TELNYX_SIP_USER",
                  "TELNYX_SIP_PASSWORD", "AGENT_NUMBER", "MY_PHONE")
        if not os.getenv(k)
    ]
    if missing:
        print(f"Missing secrets: {', '.join(missing)}")
        return 1

    user = os.environ["TELNYX_SIP_USER"].strip()
    password = os.environ["TELNYX_SIP_PASSWORD"].strip()
    number = os.environ["AGENT_NUMBER"].strip()
    my_phone = os.environ["MY_PHONE"].strip()
    if not E164.match(my_phone):
        print("MY_PHONE must look like +15551234567 (plus sign, 1, ten digits, no spaces).")
        return 1
    if not E164.match(number):
        print("AGENT_NUMBER must look like +15551234567 (plus sign, 1, ten digits, no spaces).")
        return 1

    trunk = api.SIPOutboundTrunkInfo(
        name=TRUNK_NAME,
        address="sip.telnyx.com",
        numbers=[number],  # caller ID: your phone shows the contact you saved
        auth_username=user,
        auth_password=password,
        # Telnyx matches the call to your account by this header (their LiveKit guide)
        headers={"X-Telnyx-Username": user},
    )
    # PHONE_CODECS (repo variable), e.g. "PCMU" or "G722,PCMU": offer only these
    # audio formats to Telnyx.
    # Default PCMU: letting LiveKit and Telnyx negotiate made calls choppy.
    codecs = [c.strip() for c in (os.getenv("PHONE_CODECS") or "PCMU").split(",") if c.strip()]
    if codecs:
        trunk.media.CopyFrom(api.SIPMediaConfig(
            only_listed_codecs=True,
            codecs=[api.SIPCodec(name=c) for c in codecs],
        ))
        print(f"Outbound audio formats limited to: {', '.join(codecs)}")

    lk = api.LiveKitAPI()
    try:
        existing = await lk.sip.list_sip_outbound_trunk(api.ListSIPOutboundTrunkRequest())
        match = [t for t in existing.items if t.name == TRUNK_NAME]
        if match:
            result = await lk.sip.update_sip_outbound_trunk(match[0].sip_trunk_id, trunk)
            print(f"Updated outbound trunk {result.sip_trunk_id}")
        else:
            result = await lk.sip.create_sip_outbound_trunk(api.CreateSIPOutboundTrunkRequest(trunk=trunk))
            print(f"Created outbound trunk {result.sip_trunk_id}")
        await setup_inbound(lk, number, my_phone)
    finally:
        await lk.aclose()
    print("Phone setup done. Calls both ways are wired.")
    return 0


async def setup_inbound(lk: api.LiveKitAPI, number: str, my_phone: str) -> None:
    trunk = api.SIPInboundTrunkInfo(
        name=IN_TRUNK_NAME,
        numbers=[number],
        # No caller filter here: Verizon's caller-ID format doesn't always match
        # exactly, which made LiveKit reject your own calls ("404 No trunk found").
        # The agent checks the caller instead and hangs up on anyone else.
        krisp_enabled=True,
    )
    existing = await lk.sip.list_sip_inbound_trunk(api.ListSIPInboundTrunkRequest())
    match = [t for t in existing.items if t.name == IN_TRUNK_NAME]
    if match:
        trunk_id = (await lk.sip.update_sip_inbound_trunk(match[0].sip_trunk_id, trunk)).sip_trunk_id
        print(f"Updated inbound trunk {trunk_id}")
    else:
        trunk_id = (await lk.sip.create_sip_inbound_trunk(api.CreateSIPInboundTrunkRequest(trunk=trunk))).sip_trunk_id
        print(f"Created inbound trunk {trunk_id}")

    rule = api.SIPDispatchRule(dispatch_rule_individual=api.SIPDispatchRuleIndividual(room_prefix="inbound-"))
    room_config = api.RoomConfiguration(
        agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME, metadata=json.dumps({"mode": "inbound"}))]
    )
    rules = await lk.sip.list_sip_dispatch_rule(api.ListSIPDispatchRuleRequest())
    match = [r for r in rules.items if r.name == RULE_NAME]
    if match:
        info = api.SIPDispatchRuleInfo(
            name=RULE_NAME, rule=rule, trunk_ids=[trunk_id], room_config=room_config
        )
        rid = (await lk.sip.update_sip_dispatch_rule(match[0].sip_dispatch_rule_id, info)).sip_dispatch_rule_id
        print(f"Updated dispatch rule {rid}")
    else:
        rid = (await lk.sip.create_sip_dispatch_rule(api.CreateSIPDispatchRuleRequest(
            name=RULE_NAME, rule=rule, trunk_ids=[trunk_id], room_config=room_config
        ))).sip_dispatch_rule_id
        print(f"Created dispatch rule {rid}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
