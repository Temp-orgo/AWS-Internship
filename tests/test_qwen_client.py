"""Tests for the Qwen generative parser client.

All tests use mocks. No real model is loaded. No GPU memory is allocated.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from ai_service.llm.qwen_client import (
    QwenGenerativeClient,
    ModelLoadError,
    ModelGenerationError,
)
from ai_service.llm import JobParserLLM

class TestClientInitialization:
    def test_default_initialization(self, monkeypatch):
        monkeypatch.delenv("JOB_PARSER_MODEL", raising=False)
        client = QwenGenerativeClient()
        assert not client.is_loaded
        assert client.model_path is not None
        assert client._device_setting == "auto"
        assert client._dtype_setting == "auto"
        assert client.max_new_tokens == 2048

    def test_explicit_args_override_env(self, monkeypatch):
        monkeypatch.setenv("JOB_PARSER_DEVICE", "cpu")
        client = QwenGenerativeClient(device="cuda")
        assert client._device_setting == "cuda"

    def test_env_vars_read(self, monkeypatch):
        monkeypatch.setenv("JOB_PARSER_MAX_NEW_TOKENS", "1024")
        client = QwenGenerativeClient()
        assert client.max_new_tokens == 1024

class TestDeviceResolution:
    @patch("torch.cuda.is_available", return_value=True)
    def test_auto_resolves_to_cuda(self, mock_is_available):
        assert QwenGenerativeClient._resolve_device("auto") == "cuda"

    @patch("torch.cuda.is_available", return_value=False)
    def test_auto_resolves_to_cpu(self, mock_is_available):
        assert QwenGenerativeClient._resolve_device("auto") == "cpu"

    @patch("torch.cuda.is_available", return_value=True)
    def test_cuda_accepted_if_available(self, mock_is_available):
        assert QwenGenerativeClient._resolve_device("cuda") == "cuda"

    @patch("torch.cuda.is_available", return_value=False)
    def test_cuda_raises_if_unavailable(self, mock_is_available):
        with pytest.raises(ValueError, match="requested but CUDA is not available"):
            QwenGenerativeClient._resolve_device("cuda")

    def test_cpu_always_works(self):
        assert QwenGenerativeClient._resolve_device("cpu") == "cpu"

    def test_invalid_device_raises(self):
        with pytest.raises(ValueError, match="JOB_PARSER_DEVICE must be one of"):
            QwenGenerativeClient._resolve_device("tpu")

class TestDtypeResolution:
    def test_auto_dtype(self):
        import torch
        assert QwenGenerativeClient._resolve_dtype("auto") == torch.bfloat16

    def test_valid_dtypes(self):
        import torch
        assert QwenGenerativeClient._resolve_dtype("float16") == torch.float16
        assert QwenGenerativeClient._resolve_dtype("bfloat16") == torch.bfloat16
        assert QwenGenerativeClient._resolve_dtype("float32") == torch.float32

    def test_invalid_dtype_raises(self):
        with pytest.raises(ValueError, match="JOB_PARSER_DTYPE must be one of"):
            QwenGenerativeClient._resolve_dtype("int8")

class TestLazyLoading:
    @patch("torch.cuda.is_available", return_value=False)
    @patch("transformers.AutoModelForCausalLM.from_pretrained")
    @patch("transformers.AutoTokenizer.from_pretrained")
    def test_lazy_loading(self, mock_tokenizer, mock_model, mock_cuda):
        client = QwenGenerativeClient(device="cpu")
        assert not client.is_loaded
        
        mock_model.return_value = MagicMock()
        mock_tokenizer.return_value = MagicMock()
        
        client.load()
        assert client.is_loaded
        mock_model.assert_called_once()
        mock_tokenizer.assert_called_once()
        
        # Second load should do nothing
        client.load()
        mock_model.assert_called_once()

    @patch("torch.cuda.is_available", return_value=False)
    @patch("transformers.AutoModelForCausalLM.from_pretrained")
    @patch("transformers.AutoTokenizer.from_pretrained")
    def test_generate_triggers_load(self, mock_tokenizer, mock_model, mock_cuda):
        client = QwenGenerativeClient(device="cpu")
        mock_model.return_value = MagicMock()
        
        mock_tok_instance = MagicMock()
        mock_tok_instance.apply_chat_template.return_value = MagicMock()
        mock_tok_instance.apply_chat_template.return_value.to.return_value = {"input_ids": MagicMock(), "attention_mask": MagicMock()}
        mock_tok_instance.batch_decode.return_value = ["response"]
        mock_tokenizer.return_value = mock_tok_instance
        
        client.generate("hello")
        assert client.is_loaded

class TestProtocolCompliance:
    def test_is_job_parser_llm(self):
        assert issubclass(QwenGenerativeClient, JobParserLLM)

class TestErrorHandling:
    @patch("torch.cuda.is_available", return_value=False)
    @patch("transformers.AutoModelForCausalLM.from_pretrained", side_effect=FileNotFoundError("Model not found"))
    @patch("transformers.AutoTokenizer.from_pretrained")
    def test_model_load_error(self, mock_tokenizer, mock_model, mock_cuda):
        client = QwenGenerativeClient(device="cpu")
        with pytest.raises(ModelLoadError):
            client.load()

    @patch("torch.cuda.is_available", return_value=False)
    @patch("transformers.AutoModelForCausalLM.from_pretrained")
    @patch("transformers.AutoTokenizer.from_pretrained", side_effect=FileNotFoundError("Tokenizer not found"))
    def test_tokenizer_load_error(self, mock_tokenizer, mock_model, mock_cuda):
        client = QwenGenerativeClient(device="cpu")
        with pytest.raises(ModelLoadError):
            client.load()

    @patch("torch.cuda.is_available", return_value=False)
    @patch("transformers.AutoModelForCausalLM.from_pretrained")
    @patch("transformers.AutoTokenizer.from_pretrained")
    def test_generation_error(self, mock_tokenizer, mock_model, mock_cuda):
        client = QwenGenerativeClient(device="cpu")
        
        mock_model_instance = MagicMock()
        mock_model_instance.generate.side_effect = RuntimeError("CUDA OOM")
        mock_model.return_value = mock_model_instance
        
        mock_tok_instance = MagicMock()
        mock_tokenizer.return_value = mock_tok_instance
        
        with pytest.raises(ModelGenerationError):
            client.generate("hello")
