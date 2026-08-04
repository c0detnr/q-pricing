"""Modül 6: ERP'ye yazma.

Onaylanmış kayıtların hedef ERP tablosuna INSERT işlemi.
"""

from src.erp.writer import write_to_erp, write_to_erp_fiyat_alma

__all__ = ["write_to_erp", "write_to_erp_fiyat_alma"]
