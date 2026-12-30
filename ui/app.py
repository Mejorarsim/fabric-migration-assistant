"""Web page. Run with: streamlit run ui/app.py"""
import os

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
MODES = {
    "Keyword and vector, reranked": "hybrid_rerank",
    "Keyword and vector": "hybrid",
    "Vector only": "vector",
    "Keyword only": "keyword",
}

st.set_page_config(page_title="Synapse to Fabric migration assistant")
st.title("Synapse to Fabric migration assistant")
st.caption("Answers come only from public Microsoft documentation, with the sections used shown underneath.")

question = st.text_input("Your question", placeholder="How do I migrate a dedicated SQL pool to a Fabric warehouse?")
mode = MODES[st.selectbox("Retrieval", list(MODES))]
answer_it = st.toggle("Write an answer (needs a model key on the server)", value=True)

if question:
    path = "/ask" if answer_it else "/search"
    try:
        response = httpx.post(API_URL + path, json={"question": question, "mode": mode}, timeout=90)
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        st.error(error.response.json().get("detail", str(error)))
        st.stop()
    except httpx.HTTPError as error:
        st.error(f"Could not reach the API at {API_URL}: {error}")
        st.stop()
    data = response.json()
    if answer_it:
        st.markdown(data["answer"])
        st.caption(f"{data['seconds']} seconds, {data['usage'].get('total_tokens', 0)} tokens")
        sources = data["sources"]
    else:
        sources = [dict(s, n=i, cited=False) for i, s in enumerate(data["results"], start=1)]
    st.subheader("Sources")
    for source in sources:
        label = f"[{source['n']}] {source['heading']}" + (" (cited)" if source["cited"] else "")
        with st.expander(label):
            st.markdown(f"[Open the page]({source['url']})")
            st.text(source["body"])
