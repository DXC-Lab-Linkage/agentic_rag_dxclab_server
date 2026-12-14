"""Save and load the FAISS vector index without pickle

LangChain's FAISS.save_local / load_local store the documents in index.pkl.
Loading a pickle file can run any code written in it, so a replaced index.pkl would run code when the app starts.
This module stores the documents in docstore.json instead, which contains only data.

Files in the index folder:
  - index.faiss:    vectors (FAISS binary format)
  - docstore.json:  documents (text and metadata) and the mapping from vector number to document id
"""

import json
from pathlib import Path

import faiss
from langchain_community.docstore.in_memory import InMemoryDocstore
from langchain_community.vectorstores.faiss import FAISS
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

FAISS_FILE_NAME = "index.faiss"
DOCSTORE_FILE_NAME = "docstore.json"
DOCSTORE_FORMAT_VERSION = 1


def save_index(vector_store: FAISS, folder: Path) -> None:
    """
    Save a FAISS vector store to the folder (index.faiss + docstore.json).

    Args:
      vector_store (FAISS): Vector store to save.
      folder (Path): Output folder.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    faiss.write_index(vector_store.index, str(folder / FAISS_FILE_NAME))

    ids = [vector_store.index_to_docstore_id[i] for i in range(vector_store.index.ntotal)]
    docs = {}
    for doc_id in ids:
        doc = vector_store.docstore.search(doc_id)
        if not isinstance(doc, Document):
            raise ValueError(f"Document {doc_id} was not found in the docstore.")
        docs[doc_id] = {"page_content": doc.page_content, "metadata": doc.metadata}
    data = {"version": DOCSTORE_FORMAT_VERSION, "index_to_docstore_id": ids, "docs": docs}
    with open(folder / DOCSTORE_FILE_NAME, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def load_index(folder: Path, embeddings: Embeddings) -> FAISS:
    """
    Load a FAISS vector store saved by save_index.

    Args:
      folder (Path): Index folder.
      embeddings (Embeddings): Embedding model used to create the index.

    Returns:
      FAISS: The vector store.

    Raises:
      FileNotFoundError: If index.faiss or docstore.json does not exist.
      ValueError: If the files do not match.
    """
    folder = Path(folder)
    index = faiss.read_index(str(folder / FAISS_FILE_NAME))
    with open(folder / DOCSTORE_FILE_NAME, encoding="utf-8") as f:
        data = json.load(f)
    if data.get("version") != DOCSTORE_FORMAT_VERSION:
        raise ValueError(f"Unsupported {DOCSTORE_FILE_NAME} version: {data.get('version')}")

    ids = data["index_to_docstore_id"]
    if len(ids) != index.ntotal:
        raise ValueError(
            f"{DOCSTORE_FILE_NAME} has {len(ids)} documents, but {FAISS_FILE_NAME} has {index.ntotal} vectors."
        )
    docs = {}
    for doc_id in ids:
        item = data["docs"][doc_id]
        docs[doc_id] = Document(
            id=doc_id, page_content=item["page_content"], metadata=item["metadata"]
        )
    return FAISS(
        embedding_function=embeddings,
        index=index,
        docstore=InMemoryDocstore(docs),
        index_to_docstore_id=dict(enumerate(ids)),
    )
