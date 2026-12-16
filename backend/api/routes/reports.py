"""API autenticada para la generación de reportes ejecutivos."""

from fastapi import APIRouter, Depends, HTTPException, Response

from backend.schemas.reports import ExecutiveReportRequest
from backend.security import get_current_user
from backend.services.reports import DataSessionError, generate_executive_report

router = APIRouter(prefix="/reports", tags=["reports"])


@router.post("/pdf")
def generate_pdf(
    request: ExecutiveReportRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        content, filename = generate_executive_report(request, current_user["id"])
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="No se pudo generar el reporte con los datos y opciones seleccionados.",
        ) from exc

    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )