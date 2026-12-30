"""Tests for finding definitions in Terraform source."""

from pathlib import Path

from frugal_mcp.symbols.terraform import extract

SOURCE = b"""\
terraform {
  required_version = ">= 1.9"
}

provider "aws" {
  region = "us-east-1"
}

provider "aws" {
  alias = "west"
}

variable "size" {}

variable "names" {
  type = list(
    string
  )
}

locals {
  a = 1
  b = {
    c = 2
  }
}

data "aws_ami" "base" {}

resource bare "words" {}

module "net" {
  source  = "x/y"
  version = "1.0"
}
"""


def test_finds_blocks_by_the_name_they_are_referred_to() -> None:
    found = {
        s.qualname: (s.kind, s.line, s.end, s.signature) for s in extract(Path("/m.tf"), SOURCE)
    }
    assert found == {
        "provider.aws": ("provider", 5, 7, ""),
        "provider.aws.west": ("provider", 9, 11, ""),
        "var.size": ("variable", 13, 13, ""),
        "var.names": ("variable", 15, 19, "type = list( string )"),
        "local.a": ("local", 22, 22, "1"),
        "local.b": ("local", 23, 25, "{ c = 2 }"),
        "data.aws_ami.base": ("data", 28, 28, ""),
        "words": ("resource", 30, 30, ""),
        "module.net": ("module", 32, 35, 'source = "x/y", version = "1.0"'),
    }


def test_empty_file() -> None:
    assert extract(Path("/m.tf"), b"") == []
