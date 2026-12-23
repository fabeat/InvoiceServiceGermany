import base64
from datetime import date
from xml.etree import ElementTree as ET

from invoices.contracts import Address, Attachment, Contact, IssuanceSnapshot

_RSM = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
_RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
_UDT = "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"
_QDT = "urn:un:unece:uncefact:data:standard:QualifiedDataType:100"
_EXEMPTION = "Steuerbefreiung für Kleinunternehmer gemäß § 19 UStG."


def _ram(parent: ET.Element, tag: str, text: str | None = None, **attributes: str) -> ET.Element:
    element = ET.SubElement(parent, f"ram:{tag}", attributes)
    element.text = text
    return element


def _date(parent: ET.Element, value: date, *, formatted: bool = False) -> None:
    prefix = "qdt" if formatted else "udt"
    element = ET.SubElement(parent, f"{prefix}:DateTimeString", {"format": "102"})
    element.text = value.isoformat().replace("-", "")


def _money(cents: int) -> str:
    euros, remainder = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}{euros}.{remainder:02d}"


def _party(
    parent: ET.Element,
    address: Address,
    *,
    identifier: str | None = None,
    contact: Contact | None = None,
) -> ET.Element:
    if identifier is not None:
        _ram(parent, "ID", identifier)
    _ram(parent, "Name", address.name)
    if contact is not None:
        detail = _ram(parent, "DefinedTradeContact")
        if contact.name:
            _ram(detail, "PersonName", contact.name)
        if contact.phone:
            _ram(_ram(detail, "TelephoneUniversalCommunication"), "CompleteNumber", contact.phone)
        if contact.email:
            _ram(_ram(detail, "EmailURIUniversalCommunication"), "URIID", contact.email)
    postal = _ram(parent, "PostalTradeAddress")
    _ram(postal, "PostcodeCode", address.postal_code)
    _ram(postal, "LineOne", address.street)
    _ram(postal, "CityName", address.city)
    _ram(postal, "CountryID", address.country)
    return parent


def attachment_bytes(xml: bytes, item: Attachment) -> bytes:
    root = ET.fromstring(xml)
    path = (
        f"{{{_RSM}}}SupplyChainTradeTransaction/{{{_RAM}}}ApplicableHeaderTradeAgreement/"
        f"{{{_RAM}}}AdditionalReferencedDocument"
    )
    for node in root.findall(path):
        if node.findtext(f"{{{_RAM}}}IssuerAssignedID") != item.id:
            continue
        binary = node.find(f"{{{_RAM}}}AttachmentBinaryObject")
        if (
            binary is not None
            and binary.text
            and binary.get("mimeCode") == item.mime_type
            and binary.get("filename") == item.filename
        ):
            return base64.b64decode(binary.text, validate=True)
    raise ValueError("Attachment missing from verified invoice")


def build_xml(snapshot: IssuanceSnapshot) -> bytes:
    issuer = snapshot.issuer.profile
    if not issuer.tax_number and not issuer.vat_id:
        raise ValueError("The issuer has no tax identifier")
    request = snapshot.request
    totals = snapshot.totals
    exempt = issuer.tax_category == "small_business"
    category = "E" if exempt else "S"
    root = ET.Element(
        "rsm:CrossIndustryInvoice",
        {"xmlns:rsm": _RSM, "xmlns:ram": _RAM, "xmlns:udt": _UDT, "xmlns:qdt": _QDT},
    )
    context = ET.SubElement(root, "rsm:ExchangedDocumentContext")
    guideline = _ram(context, "GuidelineSpecifiedDocumentContextParameter")
    _ram(guideline, "ID", "urn:cen.eu:en16931:2017")
    document = ET.SubElement(root, "rsm:ExchangedDocument")
    _ram(document, "ID", snapshot.number)
    _ram(document, "TypeCode", "381" if snapshot.original else "380")
    _date(_ram(document, "IssueDateTime"), snapshot.issue_date)
    if snapshot.original:
        note = _ram(document, "IncludedNote")
        _ram(note, "Content", f"Stornogrund: {snapshot.original.reason}")

    transaction = ET.SubElement(root, "rsm:SupplyChainTradeTransaction")
    for index, (line, net, rate, discount) in enumerate(
        zip(request.lines, totals.line_net_cents, totals.rates, totals.discounts, strict=True),
        start=1,
    ):
        item = _ram(transaction, "IncludedSupplyChainTradeLineItem")
        _ram(_ram(item, "AssociatedDocumentLineDocument"), "LineID", str(index))
        product = _ram(item, "SpecifiedTradeProduct")
        _ram(product, "Name", line.description)
        if line.details is not None:
            _ram(product, "Description", line.details)
        agreement = _ram(item, "SpecifiedLineTradeAgreement")
        _ram(
            _ram(agreement, "NetPriceProductTradePrice"),
            "ChargeAmount",
            _money(line.unit_net_cents),
        )
        delivery = _ram(item, "SpecifiedLineTradeDelivery")
        _ram(delivery, "BilledQuantity", line.quantity, unitCode=line.unit)
        settlement = _ram(item, "SpecifiedLineTradeSettlement")
        tax = _ram(settlement, "ApplicableTradeTax")
        _ram(tax, "TypeCode", "VAT")
        _ram(tax, "CategoryCode", category)
        _ram(tax, "RateApplicablePercent", rate)
        if line.discount_percent is not None:
            allowance = _ram(settlement, "SpecifiedTradeAllowanceCharge")
            indicator = _ram(allowance, "ChargeIndicator")
            ET.SubElement(indicator, "udt:Indicator").text = "false"
            _ram(allowance, "CalculationPercent", line.discount_percent)
            _ram(allowance, "BasisAmount", _money(net + discount))
            _ram(allowance, "ActualAmount", _money(discount))
            _ram(allowance, "Reason", "Rabatt")
        _ram(
            _ram(settlement, "SpecifiedTradeSettlementLineMonetarySummation"),
            "LineTotalAmount",
            _money(net),
        )

    agreement = _ram(transaction, "ApplicableHeaderTradeAgreement")
    if request.external_reference:
        _ram(agreement, "BuyerReference", request.external_reference)
    seller = _party(
        _ram(agreement, "SellerTradeParty"),
        issuer,
        identifier=str(snapshot.issuer.issuer_id),
        contact=snapshot.seller_contact,
    )
    for scheme, identifier in (("FC", issuer.tax_number), ("VA", issuer.vat_id)):
        if identifier:
            _ram(_ram(seller, "SpecifiedTaxRegistration"), "ID", identifier, schemeID=scheme)
    _party(_ram(agreement, "BuyerTradeParty"), request.customer, contact=request.customer.contact)
    for item in request.attachments:
        document = _ram(agreement, "AdditionalReferencedDocument")
        _ram(document, "IssuerAssignedID", item.id)
        _ram(document, "TypeCode", "916")
        if item.description:
            _ram(document, "Name", item.description)
        _ram(
            document,
            "AttachmentBinaryObject",
            base64.b64encode(item.content).decode("ascii"),
            mimeCode=item.mime_type,
            filename=item.filename,
        )
    delivery = _ram(transaction, "ApplicableHeaderTradeDelivery")
    event = _ram(delivery, "ActualDeliverySupplyChainEvent")
    _date(_ram(event, "OccurrenceDateTime"), request.service_period.end)
    settlement = _ram(transaction, "ApplicableHeaderTradeSettlement")
    _ram(settlement, "InvoiceCurrencyCode", request.currency)
    if issuer.iban:
        payment = _ram(settlement, "SpecifiedTradeSettlementPaymentMeans")
        _ram(payment, "TypeCode", "58")
        _ram(_ram(payment, "PayeePartyCreditorFinancialAccount"), "IBANID", issuer.iban)
        if issuer.bic:
            _ram(_ram(payment, "PayeeSpecifiedCreditorFinancialInstitution"), "BICID", issuer.bic)
    for group in totals.groups:
        tax = _ram(settlement, "ApplicableTradeTax")
        _ram(tax, "CalculatedAmount", _money(group.tax_cents))
        _ram(tax, "TypeCode", "VAT")
        if exempt:
            _ram(tax, "ExemptionReason", _EXEMPTION)
        _ram(tax, "BasisAmount", _money(group.net_cents))
        _ram(tax, "CategoryCode", category)
        _ram(tax, "RateApplicablePercent", group.rate_percent)
    period = _ram(settlement, "BillingSpecifiedPeriod")
    _date(_ram(period, "StartDateTime"), request.service_period.start)
    _date(_ram(period, "EndDateTime"), request.service_period.end)
    if not snapshot.original:
        terms = _ram(settlement, "SpecifiedTradePaymentTerms")
        days = (snapshot.due_date - snapshot.issue_date).days
        description = (
            "Zahlbar sofort ohne Abzug."
            if days == 0
            else f"Zahlbar innerhalb von {days} Tagen ohne Abzug."
        )
        _ram(terms, "Description", description)
        _date(_ram(terms, "DueDateDateTime"), snapshot.due_date)
    amounts = _ram(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
    _ram(amounts, "LineTotalAmount", _money(totals.net_cents))
    _ram(amounts, "TaxBasisTotalAmount", _money(totals.net_cents))
    _ram(amounts, "TaxTotalAmount", _money(totals.tax_cents), currencyID=request.currency)
    _ram(amounts, "GrandTotalAmount", _money(totals.gross_cents))
    _ram(amounts, "DuePayableAmount", _money(totals.gross_cents))
    if snapshot.original:
        reference = _ram(settlement, "InvoiceReferencedDocument")
        _ram(reference, "IssuerAssignedID", snapshot.original.number)
        _date(
            _ram(reference, "FormattedIssueDateTime"), snapshot.original.issue_date, formatted=True
        )
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
