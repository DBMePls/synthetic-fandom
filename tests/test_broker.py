from __future__ import annotations

import random

from backend.agents.broker import (
    REMOVED_PLACEHOLDER,
    build_agent_prompt,
    build_self_memory_context,
    build_thread_context,
    build_zeitgeist_context,
    can_participate_in_chapter_megathread,
    can_receive_wave_1a_snippets,
    compute_momentary_register,
    compute_tag_lens_overlap,
    extract_overused_openers,
    resolve_story_access,
    select_feed_candidates,
)
from backend.agents.llm_router import StoryCacheHandle
from backend.core.db import Database
from backend.core.models import (
    Chapter,
    MemeEntry,
    ReadingState,
    ReceiptRef,
    UserTemperament,
    ZeitgeistState,
)
from backend.platforms.registry import get_cartridge
from tests.conftest import make_content_node, make_sim_user


def _make_cache(max_ch: int, tokens: int = 10000) -> StoryCacheHandle:
    return StoryCacheHandle(
        cache_key=f"ch_{max_ch}",
        mode="explicit_cache",
        model_name="gemini-2.5-flash",
        cache_id=f"cachedContents/c_{max_ch}",
        verbatim_xml=f"<NEWLY_RELEASED_CHAPTER num=\"{max_ch}\">text</NEWLY_RELEASED_CHAPTER>",
        token_count=tokens,
        max_chapter_num=max_ch,
        ttl_minutes=20,
    )


def test_hard_knowledge_walls_skim_slice_and_wave2b_detachment(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    ch4 = Chapter(
        id="ch4",
        project_id=p.id,
        chapter_num=4,
        title="Ch 4",
        raw_text="Latest chapter verbatim prose.",
        word_count=4,
        published_sim_day=6,
    )
    full_cache = _make_cache(4, tokens=200_000)
    cp_cache = _make_cache(2, tokens=80_000)

    cu_user = make_sim_user(p.id, "cu", reading_state=ReadingState(status="caught_up", last_chapter_read=4, attention=0.8))
    cu_low_att = make_sim_user(p.id, "cu_low", reading_state=ReadingState(status="caught_up", last_chapter_read=4, attention=0.15))
    behind_k = make_sim_user(p.id, "bk", reading_state=ReadingState(status="behind", last_chapter_read=2))
    behind_other = make_sim_user(p.id, "bo", reading_state=ReadingState(status="behind", last_chapter_read=1))
    behind_zero = make_sim_user(p.id, "b0", reading_state=ReadingState(status="behind", last_chapter_read=0))
    dropped = make_sim_user(p.id, "dl", reading_state=ReadingState(status="dropped_lurking", last_chapter_read=2))
    osmosis = make_sim_user(p.id, "os", reading_state=ReadingState(status="osmosis_only", last_chapter_read=0))

    # Megathread & wave_1a snippet guards strictly caught_up-only
    assert can_participate_in_chapter_megathread(cu_user) is True
    assert can_receive_wave_1a_snippets(cu_user) is True
    for non_cu in (behind_k, behind_other, dropped, osmosis):
        assert can_participate_in_chapter_megathread(non_cu) is False
        assert can_receive_wave_1a_snippets(non_cu) is False

    # caught_up gets full cache
    dec_cu = resolve_story_access(
        cu_user, current_chapter_num=4, wave_stage="wave_1b", full_story_cache=full_cache,
        checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
    )
    assert dec_cu.cache_handle is full_cache
    assert dec_cu.skim_xml_prefix is None

    # low-attention caught_up in wave_1b on N>1 with skim_slice_rate=1.0 gets skim slice
    dec_skim = resolve_story_access(
        cu_low_att, current_chapter_num=4, wave_stage="wave_1b", full_story_cache=full_cache,
        checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
        skim_slice_rate=1.0, rng=random.Random(1),
    )
    assert dec_skim.cache_handle is None
    assert dec_skim.skim_xml_prefix is not None
    assert "Latest chapter verbatim prose." in dec_skim.skim_xml_prefix
    assert "<PREVIOUSLY_PUBLISHED_CHAPTERS>" not in dec_skim.skim_xml_prefix

    # behind == K gets checkpoint_cache ONLY; behind != K, behind == 0, dropped, osmosis are detached
    dec_bk = resolve_story_access(
        behind_k, current_chapter_num=4, wave_stage="wave_1b", full_story_cache=full_cache,
        checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
    )
    assert dec_bk.cache_handle is cp_cache
    for walled in (behind_other, behind_zero, dropped, osmosis):
        dec = resolve_story_access(
            walled, current_chapter_num=4, wave_stage="wave_1b", full_story_cache=full_cache,
            checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
        )
        assert dec.cache_handle is None
        assert dec.allow_discourse_model is True

    # Wave 2b high-friction detachment scales with story_token_count and routes detached
    rng_small = random.Random(5)
    rng_large = random.Random(5)
    small_detaches = sum(
        1
        for _ in range(200)
        if resolve_story_access(
            cu_user, current_chapter_num=4, wave_stage="wave_2b", full_story_cache=full_cache,
            checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
            thread_friction=0.80, story_token_count=20_000, rng=rng_small,
        ).allow_discourse_model
    )
    large_detaches = sum(
        1
        for _ in range(200)
        if resolve_story_access(
            cu_user, current_chapter_num=4, wave_stage="wave_2b", full_story_cache=full_cache,
            checkpoint_cache=cp_cache, checkpoint_k=2, latest_chapter=ch4, project=p,
            thread_friction=0.80, story_token_count=450_000, rng=rng_large,
        ).allow_discourse_model
    )
    assert large_detaches > small_detaches > 30


def test_zeitgeist_behind_filtering_receipt_hydration_and_removed_masking(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(make_sim_user(p.id, "u1", reading_state=ReadingState(status="behind", last_chapter_read=2)))
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    n_ch1 = make_content_node(p, tick, u1.id, node_id="n1", body="Chapter 1 hot take")
    n_ch2_removed = make_content_node(p, tick, u1.id, node_id="n2", body="Secret removed text", status="removed")
    n_ch4 = make_content_node(p, tick, u1.id, node_id="n4", body="Chapter 4 huge spoiler")
    tmp_db.insert_content_nodes([n_ch1, n_ch2_removed, n_ch4])

    zg = ZeitgeistState(
        dominant_vibe="Chapter 4 chaos",
        fault_lines=["Ch 4 ending split"],
        fanon_myths=["Everyone assumes X"],
        active_memes_with_age=[
            MemeEntry(id="m1", phrase="early phrase", origin_chapter=1, age_ticks=3),
            MemeEntry(id="m4", phrase="late spoiler phrase", origin_chapter=4, age_ticks=1),
        ],
        iconic_moments=[
            ReceiptRef(node_id="n1", author_handle="u1", chapter_num=1, note="early"),
            ReceiptRef(node_id="n2", author_handle="u1", chapter_num=2, note="removed"),
            ReceiptRef(node_id="n4", author_handle="u1", chapter_num=4, note="spoiler"),
        ],
    )

    # Behind user without bleed: only Ch <= 2 receipts & memes; removed body masked; Ch 4 vibe withheld
    ctx_walled = build_zeitgeist_context(tmp_db, p.id, u1, zg, current_chapter_num=4, outsider_bleed_exposed=False)
    assert "Chapter 1 hot take" in ctx_walled
    assert REMOVED_PLACEHOLDER in ctx_walled
    assert "Secret removed text" not in ctx_walled
    assert "Chapter 4 huge spoiler" not in ctx_walled
    assert "Chapter 4 chaos" not in ctx_walled
    assert "early phrase" in ctx_walled
    assert "late spoiler phrase" not in ctx_walled

    # With outsider_bleed_exposed=True: receives ambient zeitgeist
    ctx_bleed = build_zeitgeist_context(tmp_db, p.id, u1, zg, current_chapter_num=4, outsider_bleed_exposed=True)
    assert "Chapter 4 chaos" in ctx_bleed


def test_thread_context_self_memory_openers_and_feed_routing(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(
        make_sim_user(
            p.id,
            "u1",
            reading_state=ReadingState(status="behind", last_chapter_read=2),
            active_platforms=["pwitter", "veddit"],
            active_spaces=["pwitter:global", "veddit:v/story"],
        ).model_copy(update={"current_lenses": ["character betrayal arcs"]})
    )
    u2 = tmp_db.insert_user(make_sim_user(p.id, "u2"))

    t_ch1 = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)
    t_meta = tmp_db.create_tick(p.id, "time_skip", start_sim_day=1, sim_day=3, chapter_num=None)
    t_ch4 = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=3, sim_day=4, chapter_num=4)

    # Deep thread + removed quoted preview
    n_removed = make_content_node(p, t_ch1, u2.id, node_id="n_rem", body="Should be masked", status="removed")
    root = make_content_node(p, t_ch1, u2.id, node_id="root", body="Root post", platform_id="pwitter", space_id="pwitter:global")
    r1 = make_content_node(p, t_ch1, u1.id, node_id="r1", node_type="reply", parent_id="root", root_id="root", body="My earlier reply")
    r2 = make_content_node(p, t_ch1, u2.id, node_id="r2", node_type="reply", parent_id="r1", root_id="root", body="Target reply")
    n_meta = make_content_node(p, t_meta, u2.id, node_id="n_meta", body="Meta discussion")
    n_ch4 = make_content_node(p, t_ch4, u2.id, node_id="n_ch4", body="Ch 4 spoiler post")
    n_mega = make_content_node(
        p, t_ch4, u1.id, node_id="n_mega", platform_id="veddit", space_id="veddit:v/story",
        node_type="thread", title="[Discussion]", is_megathread=True, body="Mega"
    )
    tmp_db.insert_content_nodes([n_removed, root, r1, r2, n_meta, n_ch4, n_mega])

    pw = get_cartridge("pwitter")
    thread_ctx = build_thread_context(tmp_db, p.id, r2, pw)
    assert "[ROOT" in thread_ctx
    assert "[ANCESTOR_1" in thread_ctx
    assert "[TARGET" in thread_ctx

    # Self-memory excludes megathreads
    self_mem = build_self_memory_context(tmp_db, p.id, u1.id, current_tick_id=t_ch4.id)
    assert "My earlier reply" in self_mem
    assert "Mega" not in self_mem

    # Tag-vs-lens normalized substring overlap
    assert compute_tag_lens_overlap(["betray", "unrelated"], ["character betrayal arcs"]) > 0.0

    # tick_chapter_map filters behind user's feed: Ch1 & meta pass, Ch4 blocked when outsider_bleed_rate doesn't hit
    tick_map = {t_ch1.id: 1, t_meta.id: None, t_ch4.id: 4}
    nodes_by_id = {n.id: n for n in [root, r1, r2, n_meta, n_ch4, n_removed]}

    # Use a deterministic RNG with a high first roll so outsider_bleed_rate (0.18) does not trigger
    class _NoBleedRng(random.Random):
        def random(self) -> float:
            return 0.99

    selected = select_feed_candidates(
        u1,
        pw,
        [root, n_meta, n_ch4, n_removed],
        nodes_by_id=nodes_by_id,
        author_reputations={},
        action_type="reply",
        current_chapter_num=4,
        tick_chapter_map=tick_map,
        rng=_NoBleedRng(),
    )
    selected_ids = {n.id for n in selected}
    assert "root" in selected_ids
    assert "n_meta" in selected_ids
    assert "n_ch4" not in selected_ids
    assert "n_rem" not in selected_ids

    # Overused openers & full prompt assembly
    dup1 = make_content_node(p, t_ch4, u2.id, node_id="d1", body="Honestly I think the pacing worked")
    dup2 = make_content_node(p, t_ch4, u2.id, node_id="d2", body="Honestly I think the ending was wild")
    openers = extract_overused_openers([dup1, dup2])
    assert "honestly i think" in openers

    reg = compute_momentary_register(u1, pw, rng=random.Random(3))
    assert 0.75 <= reg.temperature <= 1.05
    space = tmp_db.get_space(p.id, "pwitter:global")
    bp = build_agent_prompt(
        db=tmp_db,
        project=p,
        user=u1,
        cartridge=pw,
        space=space,
        node_type="reply",
        wave_stage="wave_2a",
        current_chapter_num=4,
        current_sim_day=4,
        current_tick_id=t_ch4.id,
        zeitgeist=ZeitgeistState(),
        story_access=resolve_story_access(
            u1, current_chapter_num=4, wave_stage="wave_2a", full_story_cache=None,
            checkpoint_cache=None, checkpoint_k=None, latest_chapter=None, project=p,
        ),
        register=reg,
        overused_openers=openers,
        target_node=r2,
    )
    assert bp.requires_title is False
    assert bp.target_node_id == "r2"
    assert "honestly i think" in bp.prompt
    assert "Reply directly to what the target user just said" in bp.prompt


def test_focal_anchor_knowledge_wall_blocks_behind_and_osmosis(tmp_db: Database) -> None:
    from backend.agents.broker import build_timeline_burst_prompt

    p = tmp_db.create_project("Anchor Wall Story", "original", "niche")
    pw = get_cartridge("pwitter")
    space = tmp_db.get_space(p.id, "pwitter:global")
    assert space is not None
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=2)

    u_cu = tmp_db.insert_user(
        make_sim_user(p.id, "cu", reading_state=ReadingState(status="caught_up", last_chapter_read=2))
    )
    u_bh = tmp_db.insert_user(
        make_sim_user(p.id, "bh", reading_state=ReadingState(status="behind", last_chapter_read=1))
    )
    u_dr = tmp_db.insert_user(
        make_sim_user(p.id, "dr", reading_state=ReadingState(status="dropped_lurking", last_chapter_read=1))
    )
    u_os = tmp_db.insert_user(
        make_sim_user(p.id, "os", reading_state=ReadingState(status="osmosis_only", last_chapter_read=0))
    )

    secret_anchor = "split the iron gate in four minutes"
    for u, should_see in [(u_cu, True), (u_bh, False), (u_dr, False), (u_os, False)]:
        bp = build_agent_prompt(
            db=tmp_db,
            project=p,
            user=u,
            cartridge=pw,
            space=space,
            node_type="post",
            wave_stage="wave_1b",
            current_chapter_num=2,
            current_sim_day=1,
            current_tick_id=tick.id,
            zeitgeist=ZeitgeistState(),
            story_access=resolve_story_access(
                u, current_chapter_num=2, wave_stage="wave_1b", full_story_cache=None,
                checkpoint_cache=None, checkpoint_k=1, latest_chapter=None, project=p,
            ),
            register=compute_momentary_register(u, pw, rng=random.Random(1)),
            focal_anchor=secret_anchor,
        )
        assert (secret_anchor in bp.prompt) is should_see

    burst = build_timeline_burst_prompt(
        project=p,
        cartridge=pw,
        space=space,
        users=[u_cu, u_bh, u_os],
        allowed_node_types=["post"],
        cache_handle=None,
        allow_discourse_model=True,
        zeitgeist=ZeitgeistState(),
        current_chapter_num=2,
        focal_anchor_by_user={
            u_cu.id: "anchor_for_caught_up",
            u_bh.id: "anchor_for_behind_blocked",
            u_os.id: "anchor_for_osmosis_blocked",
        },
        rng=random.Random(2),
    )
    assert "anchor_for_caught_up" in burst.prompt
    assert "anchor_for_behind_blocked" not in burst.prompt
    assert "anchor_for_osmosis_blocked" not in burst.prompt


def test_select_feed_candidates_soft_decay_priority_and_root_spread(tmp_db: Database) -> None:
    p = tmp_db.create_project("Spread Story", "original", "niche")
    vd = get_cartridge("veddit")
    u1 = tmp_db.insert_user(
        make_sim_user(
            p.id, "u1", reading_state=ReadingState(status="caught_up", last_chapter_read=2),
            active_platforms=["veddit"], active_spaces=["veddit:v/story"],
        )
    )
    u2 = tmp_db.insert_user(make_sim_user(p.id, "u2", active_platforms=["veddit"], active_spaces=["veddit:v/story"]))
    t1 = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)

    r_old = make_content_node(
        p, t1, u2.id, node_id="r_old", platform_id="veddit", space_id="veddit:v/story",
        node_type="thread", title="Old prediction", body="Old bold prediction.",
    ).model_copy(update={"sim_day": 1})
    r_recent = make_content_node(
        p, t1, u2.id, node_id="r_recent", platform_id="veddit", space_id="veddit:v/story",
        node_type="thread", title="Recent thread", body="Recent take.",
    ).model_copy(update={"sim_day": 10})
    nodes = [r_old, r_recent]
    nodes_by_id = {n.id: n for n in nodes}

    # With soft decay + priority boost + r_recent already targeted, r_old ranks first
    ranked = select_feed_candidates(
        u1,
        vd,
        nodes,
        nodes_by_id=nodes_by_id,
        author_reputations={},
        action_type="reply",
        current_chapter_num=2,
        current_sim_day=12,
        already_targeted_root_counts={"r_recent": 2},
        recency_decay_rate=0.02,
        priority_node_ids={"r_old"},
        rng=random.Random(5),
        limit=2,
    )
    assert [n.id for n in ranked] == ["r_old", "r_recent"]


def test_self_memory_anti_flanderization_single_and_batched_prompts(tmp_db: Database) -> None:
    from backend.agents.broker import (
        build_crowd_batch_prompt,
        build_nested_subtree_prompt,
        build_timeline_burst_prompt,
    )

    p = tmp_db.create_project("Memory Story", "original", "niche")
    vd = get_cartridge("veddit")
    pw = get_cartridge("pwitter")
    vd_space = next(s for s in tmp_db.list_spaces(p.id) if s.platform_id == "veddit")
    pw_space = next(s for s in tmp_db.list_spaces(p.id) if s.platform_id == "pwitter")

    u1 = tmp_db.insert_user(
        make_sim_user(
            p.id, "u1", reading_state=ReadingState(status="caught_up", last_chapter_read=2),
            active_platforms=["veddit", "pwitter"], active_spaces=[vd_space.space_id, pw_space.space_id],
        )
    )
    u2 = tmp_db.insert_user(
        make_sim_user(
            p.id, "u2", reading_state=ReadingState(status="caught_up", last_chapter_read=2),
            active_platforms=["veddit", "pwitter"], active_spaces=[vd_space.space_id, pw_space.space_id],
        )
    )
    t1 = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)
    t2 = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=2, sim_day=3, chapter_num=2)

    prior_post = make_content_node(
        p, t1, u1.id, node_id="prior_1", platform_id="veddit", space_id=vd_space.space_id,
        node_type="thread", title="Old bit", body="I thought this was cozy slice of life.",
    )
    root = make_content_node(
        p, t2, u2.id, node_id="root_2", platform_id="veddit", space_id=vd_space.space_id,
        node_type="thread", title="Ch 2 thread", body="Chapter 2 was intense.",
    )
    tmp_db.insert_content_nodes([prior_post, root])

    mem_ctx = build_self_memory_context(tmp_db, p.id, u1.id, current_tick_id=t2.id)
    assert "I thought this was cozy slice of life." in mem_ctx
    assert "never re-introduce or repeat" in mem_ctx.lower()

    reg = compute_momentary_register(u1, vd, rng=random.Random(1))
    access = resolve_story_access(
        u1, current_chapter_num=2, wave_stage="wave_2a", full_story_cache=None,
        checkpoint_cache=None, checkpoint_k=None, latest_chapter=None, project=p, force_detached=True,
    )
    single = build_agent_prompt(
        db=tmp_db, project=p, user=u1, cartridge=vd, space=vd_space, node_type="reply",
        wave_stage="wave_2a", current_chapter_num=2, current_sim_day=3, current_tick_id=t2.id,
        zeitgeist=ZeitgeistState(), story_access=access, register=reg, target_node=root,
    )
    assert "never re-introduce or repeat" in single.system_instruction.lower()
    assert "I thought this was cozy slice of life." in single.prompt

    st = build_nested_subtree_prompt(
        db=tmp_db, project=p, anchor_node=root, root_node=root, cartridge=vd, space=vd_space,
        users=[u1, u2], target_turns=5, max_turns_by_user={u1.id: 3, u2.id: 3},
        cache_handle=None, allow_discourse_model=True, zeitgeist=ZeitgeistState(),
        current_chapter_num=2, rng=random.Random(2),
    )
    assert "already_said" in st.prompt
    assert "I thought this was cozy slice of life." in st.prompt
    assert "never re-introduce or repeat" in st.system_instruction.lower()
    assert "parent_ref='ROOT'" in st.prompt
    assert "NOT a single linear chain" in st.prompt

    tb = build_timeline_burst_prompt(
        project=p, cartridge=pw, space=pw_space, users=[u1, u2],
        allowed_node_types=["post", "quote", "reply"], cache_handle=None,
        allow_discourse_model=True, zeitgeist=ZeitgeistState(), current_chapter_num=2,
        db=tmp_db, rng=random.Random(3),
    )
    assert "already_said" in tb.prompt
    assert "I thought this was cozy slice of life." in tb.prompt
    assert "never re-introduce or repeat" in tb.system_instruction.lower()

    cb = build_crowd_batch_prompt(
        db=tmp_db, project=p, target_node=root, root_node=root, cartridge=vd, space=vd_space,
        users=[u1, u2], cache_handle=None, allow_discourse_model=True,
        zeitgeist=ZeitgeistState(), current_chapter_num=2, rng=random.Random(4),
    )
    assert "already_said" in cb.prompt
    assert "I thought this was cozy slice of life." in cb.prompt
    assert "never re-introduce or repeat" in cb.system_instruction.lower()

    # Thread context marks viewer's own earlier sibling comment so agents never self-quote
    own_sib = make_content_node(
        p, t2, u1.id, node_id="sib_own", platform_id="veddit", space_id=vd_space.space_id,
        node_type="reply", parent_id="root_2", root_id="root_2", body="My own earlier reply.",
    )
    tmp_db.insert_content_nodes([own_sib])
    tctx = build_thread_context(
        tmp_db, p.id, root, vd, handle_by_id={u1.id: u1.handle, u2.id: u2.handle}, viewer_user_id=u1.id
    )
    assert "YOUR OWN EARLIER COMMENT" in tctx
