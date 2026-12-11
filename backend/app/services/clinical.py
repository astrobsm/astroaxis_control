"""Clinical product information for the field.

READ-ONLY TO THE PEOPLE WHO PRESENT IT
======================================
A representative can search, read and record what they were asked. They cannot
edit a word of it. What they say about a medical device is a product claim,
and a claim that drifts from the approved product information is a regulatory
problem for the company whoever said it. Editing is an approval route, not a
text box.

CONTRAINDICATIONS COME BACK FIRST
=================================
Every read returns `contraindications` as its own field, never folded into the
prose. The source document buries "do not use on dry wounds" mid-paragraph
between two benefit claims; a representative who repeats the paragraph and
misses that sentence can cause a patient harm.

WHAT WAS ASKED IS WORTH KNOWING
===============================
`search` counts the FAQs that matched. The questions the field is actually
being asked are the best guide to what the next version of this content
should answer, and nobody can report that from memory.
"""
from __future__ import annotations

import json as _json
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def seed(session: AsyncSession, *, actor=None) -> dict:
    """Load the dossiers and teaching material, and match them to products.

    Safe to run again. A dossier already approved is left untouched: a
    redeploy must not push approved claims back to draft.
    """
    from app.services.clinical_content import DOSSIERS, RESOURCES

    loaded, skipped, matched = [], [], {}

    for d in DOSSIERS:
        existing = (await session.execute(
            text("SELECT id, status FROM clinical_dossiers WHERE code = :c"),
            {"c": d["code"]})).mappings().first()
        if existing:
            skipped.append({"code": d["code"],
                            "why": f"already present ({existing['status']})"})
            dossier_id = existing["id"]
        else:
            row = (await session.execute(
                text("""INSERT INTO clinical_dossiers
                            (code, product_name, strapline, overview,
                             composition, mechanism, indications, how_to_use,
                             precautions, contraindications, storage,
                             evidence, source_document, status)
                        VALUES (:c, :n, :s, :o,
                                CAST(:comp AS jsonb), CAST(:mech AS jsonb),
                                CAST(:ind AS jsonb), CAST(:use AS jsonb),
                                CAST(:prec AS jsonb), CAST(:contra AS jsonb),
                                CAST(:stor AS jsonb), CAST(:ev AS jsonb),
                                :src, 'DRAFT')
                     RETURNING id"""),
                {"c": d["code"], "n": d["product_name"],
                 "s": d.get("strapline"), "o": d["overview"],
                 "comp": _json.dumps(d["composition"]),
                 "mech": _json.dumps(d["mechanism"]),
                 "ind": _json.dumps(d["indications"]),
                 "use": _json.dumps(d["how_to_use"]),
                 "prec": _json.dumps(d["precautions"]),
                 "contra": _json.dumps(d["contraindications"]),
                 "stor": _json.dumps(d["storage"]),
                 "ev": _json.dumps(d["evidence"]),
                 "src": d["source_document"]})).first()
            dossier_id = row.id
            for i, (q, a) in enumerate(d["faqs"]):
                await session.execute(
                    text("""INSERT INTO clinical_faqs
                                (dossier_id, question, answer, sequence)
                            VALUES (:d, :q, :a, :s)"""),
                    {"d": str(dossier_id), "q": q, "a": a, "s": i})
            loaded.append({"code": d["code"], "name": d["product_name"],
                           "faqs": len(d["faqs"])})

        # Match to the real products. ILIKE on the name because the SKUs in
        # the catalogue do not follow the dossier codes, and a dossier
        # legitimately covers several sizes of the same product.
        names = []
        for pattern in d["matches"]:
            rows = (await session.execute(
                text("SELECT id, name FROM products WHERE name ILIKE :p"),
                {"p": f"%{pattern}%"})).mappings().all()
            for r in rows:
                await session.execute(
                    text("""INSERT INTO clinical_dossier_products
                                (dossier_id, product_id)
                            VALUES (:d, :p)
                            ON CONFLICT DO NOTHING"""),
                    {"d": str(dossier_id), "p": str(r["id"])})
                names.append(r["name"])
        matched[d["code"]] = names

    for r in RESOURCES:
        done = (await session.execute(
            text("SELECT 1 FROM clinical_resources WHERE code = :c"),
            {"c": r["code"]})).first()
        if done:
            skipped.append({"code": r["code"], "why": "already present"})
            continue
        await session.execute(
            text("""INSERT INTO clinical_resources
                        (code, title, kind, summary, sections,
                         references_json, source_document, status)
                    VALUES (:c, :t, :k, :s, CAST(:sec AS jsonb),
                            CAST(:ref AS jsonb), :src, 'DRAFT')"""),
            {"c": r["code"], "t": r["title"], "k": r["kind"],
             "s": r["summary"], "sec": _json.dumps(r["sections"]),
             "ref": _json.dumps(r["references"]),
             "src": r["source_document"]})
        loaded.append({"code": r["code"], "name": r["title"],
                       "sections": len(r["sections"])})

    return {
        "loaded": loaded, "skipped": skipped, "products_matched": matched,
        "note": ("Loaded as DRAFT. These are product claims: somebody with "
                 "authority confirms they match what is registered before "
                 "anybody presents them in the field."),
    }


async def dossiers(session: AsyncSession, *,
                   include_draft: bool = True) -> list[dict]:
    """Every dossier, with the products it speaks for."""
    where = "" if include_draft else " WHERE d.status = 'APPROVED'"
    rows = (await session.execute(text(f"""
        SELECT d.id, d.code, d.product_name, d.strapline, d.overview,
               d.contraindications, d.version, d.status, d.approved_by,
               d.source_document,
               COALESCE(
                 (SELECT json_agg(p.name ORDER BY p.name)
                    FROM clinical_dossier_products dp
                    JOIN products p ON p.id = dp.product_id
                   WHERE dp.dossier_id = d.id), '[]') AS products,
               (SELECT COUNT(*) FROM clinical_faqs f
                 WHERE f.dossier_id = d.id) AS faq_count
          FROM clinical_dossiers d{where}
      ORDER BY d.product_name
    """))).mappings().all()

    return [{
        "id": str(r["id"]), "code": r["code"],
        "product_name": r["product_name"], "strapline": r["strapline"],
        "overview": r["overview"],
        # Returned on the list as well as the detail: a representative
        # scanning the list should see the warnings without opening anything.
        "contraindications": r["contraindications"],
        "products": r["products"], "faq_count": r["faq_count"],
        "version": r["version"], "status": r["status"],
        "approved_by": r["approved_by"],
        "source_document": r["source_document"],
    } for r in rows]


async def dossier(session: AsyncSession, *, code: str) -> dict:
    """One dossier in full, with its FAQs."""
    r = (await session.execute(
        text("SELECT * FROM clinical_dossiers WHERE code = :c"),
        {"c": code})).mappings().first()
    if r is None:
        raise HTTPException(status_code=404, detail="No such dossier.")

    faqs = (await session.execute(
        text("""SELECT id, question, answer FROM clinical_faqs
                 WHERE dossier_id = :d ORDER BY sequence"""),
        {"d": str(r["id"])})).mappings().all()

    products = (await session.execute(
        text("""SELECT p.name, p.sku FROM clinical_dossier_products dp
                  JOIN products p ON p.id = dp.product_id
                 WHERE dp.dossier_id = :d ORDER BY p.name"""),
        {"d": str(r["id"])})).mappings().all()

    return {
        "id": str(r["id"]), "code": r["code"],
        "product_name": r["product_name"], "strapline": r["strapline"],
        "overview": r["overview"], "composition": r["composition"],
        "mechanism": r["mechanism"], "indications": r["indications"],
        "how_to_use": r["how_to_use"], "precautions": r["precautions"],
        "contraindications": r["contraindications"], "storage": r["storage"],
        "evidence": r["evidence"],
        "products": [{"name": p["name"], "sku": p["sku"]} for p in products],
        "faqs": [{"id": str(f["id"]), "question": f["question"],
                  "answer": f["answer"]} for f in faqs],
        "version": r["version"], "status": r["status"],
        "approved_by": r["approved_by"],
        "source_document": r["source_document"],
        "not_approved_warning": (
            None if r["status"] == "APPROVED" else
            "This content has not been approved. Do not present it as "
            "company product information until it has been."),
    }


async def search(session: AsyncSession, *, q: str) -> dict:
    """Find an answer fast, and record what was asked.

    Full-text first, falling back to a plain match: somebody in a clinic
    types a word, and a search that returns nothing because the stemming
    disagreed is worse than one that returns too much.
    """
    q = (q or "").strip()
    if len(q) < 2:
        raise HTTPException(status_code=400,
                            detail="Give at least two characters to search.")

    rows = (await session.execute(text("""
        SELECT f.id, f.question, f.answer, d.code, d.product_name,
               ts_rank(to_tsvector('english', f.question || ' ' || f.answer),
                       plainto_tsquery('english', :q)) AS rank
          FROM clinical_faqs f
          JOIN clinical_dossiers d ON d.id = f.dossier_id
         WHERE to_tsvector('english', f.question || ' ' || f.answer)
               @@ plainto_tsquery('english', :q)
            OR f.question ILIKE :like OR f.answer ILIKE :like
      ORDER BY rank DESC, f.sequence
         LIMIT 20
    """), {"q": q, "like": f"%{q}%"})).mappings().all()

    if rows:
        await session.execute(
            text("""UPDATE clinical_faqs SET asked_count = asked_count + 1
                     WHERE id = ANY(:ids)"""),
            {"ids": [str(r["id"]) for r in rows[:3]]})

    return {
        "query": q,
        "results": [{
            "question": r["question"], "answer": r["answer"],
            "product": r["product_name"], "code": r["code"],
        } for r in rows],
        "count": len(rows),
        "note": (None if rows else
                 "Nothing matched. Do not improvise an answer about a "
                 "medical device -- say you will check and come back."),
    }


async def for_product(session: AsyncSession, *, product_id: UUID) -> dict:
    """The dossier covering a product, if there is one."""
    r = (await session.execute(
        text("""SELECT d.code FROM clinical_dossier_products dp
                  JOIN clinical_dossiers d ON d.id = dp.dossier_id
                 WHERE dp.product_id = :p LIMIT 1"""),
        {"p": str(product_id)})).first()
    if r is None:
        raise HTTPException(
            status_code=404,
            detail="No clinical information is held for this product.")
    return await dossier(session, code=r.code)


async def resources(session: AsyncSession) -> list[dict]:
    """Teaching material a representative can present."""
    rows = (await session.execute(text("""
        SELECT code, title, kind, summary, sections, references_json,
               version, status, approved_by, source_document
          FROM clinical_resources ORDER BY title
    """))).mappings().all()
    return [{
        "code": r["code"], "title": r["title"], "kind": r["kind"],
        "summary": r["summary"], "sections": r["sections"],
        "references": r["references_json"], "version": r["version"],
        "status": r["status"], "approved_by": r["approved_by"],
        "source_document": r["source_document"],
    } for r in rows]


async def approve(session: AsyncSession, *, code: str, approved_by: str,
                  kind: str = "dossier") -> dict:
    """Confirm the content matches what is registered, against a name."""
    approved_by = (approved_by or "").strip()
    if len(approved_by) < 3:
        raise HTTPException(
            status_code=400,
            detail="Approval is recorded against a person, so name them.")

    table = "clinical_dossiers" if kind == "dossier" else "clinical_resources"
    label = "product_name" if kind == "dossier" else "title"
    row = (await session.execute(
        text(f"""UPDATE {table}
                    SET status = 'APPROVED', approved_by = :by,
                        approved_at = NOW(), updated_at = NOW()
                  WHERE code = :c
              RETURNING {label} AS name"""),
        {"by": approved_by, "c": code})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return {"code": code, "name": row.name, "status": "APPROVED",
            "approved_by": approved_by}
