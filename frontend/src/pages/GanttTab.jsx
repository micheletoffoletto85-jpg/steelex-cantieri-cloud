/**
 * Diagramma di Gantt + Cronoprogramma
 * Collega le fasi di lavoro ai SAL (Stato Avanzamento Lavori)
 */
import { useState, useMemo, useRef, useEffect } from 'react'
import { useQuery, useMutation, useQueryClient } from 'react-query'
import { Plus, Trash2, X, Edit2, Save, AlertTriangle, CheckCircle2, Clock, PauseCircle, Calendar, Sparkles, Loader2, Eye, EyeOff, Users, GripVertical, FileDown, ClipboardList, BarChart2, List } from 'lucide-react'
import toast from 'react-hot-toast'
import api from '../lib/api'
import { useAuth } from '../lib/auth'
import dayjs from 'dayjs'
import 'dayjs/locale/it'
dayjs.locale('it')

// ── Esporta Gantt in PDF (A4 landscape, branded STEELEX) ──────────────────
async function esportaGanttPDF(fasi, salList, cantiere) {
  const { jsPDF } = await import('jspdf')

  if (!fasi || fasi.length === 0) { toast.error('Nessuna fase da esportare'); return }

  const doc = new jsPDF({ orientation: 'landscape', unit: 'mm', format: 'a4' })
  const PW = 297, PH = 210
  const ML = 12, MR = 12, MT = 12, MB = 12

  // ── Colori brand ──
  const ORANGE = [255, 107, 0]
  const DARK   = [28,  28, 28]
  const LIGHT  = [241, 245, 249]
  const GRAY   = [100, 116, 132]

  const STATO_COLORS = {
    pianificata: [148, 163, 184],
    in_corso:    [59,  130, 246],
    completata:  [34,  197, 94],
    in_ritardo:  [239, 68,  68],
    sospesa:     [245, 158, 11],
  }
  const STATO_LABEL = {
    pianificata: 'Pianificata', in_corso: 'In Corso', completata: 'Completata',
    in_ritardo: 'In Ritardo', sospesa: 'Sospesa',
  }

  // ── Layout ──
  const LABEL_W = 58   // larghezza colonna nome fase
  const PCT_W   = 12   // colonna % a destra
  const GANTT_X = ML + LABEL_W
  const GANTT_W = PW - ML - MR - LABEL_W - PCT_W
  const HEADER_H = 18  // altezza header pagina
  const AXIS1_H  = 7   // riga mesi
  const AXIS2_H  = 6   // riga settimane
  const ROW_H    = 8   // altezza riga fase
  const BAR_PAD  = 1.5 // padding verticale dentro la riga
  const FOOTER_H = 6   // spazio riservato al footer in fondo pagina

  // ── Range date ──
  const oggi = dayjs().startOf('day')
  const dateFlat = fasi.flatMap(f => [f.data_inizio, f.data_fine_prevista, f.data_fine_reale].filter(Boolean).map(d => dayjs(d).startOf('day')))
    .filter(d => d.isValid())
  // Solo i giorni di lavoro: dal primo inizio all'ultima fine (niente giorni prima/dopo)
  const minD = dateFlat.length ? dateFlat.reduce((a,b) => a.isBefore(b)?a:b) : oggi
  const maxD = dateFlat.length ? dateFlat.reduce((a,b) => a.isAfter(b)?a:b) : oggi.add(60,'day')
  const totalDays = maxD.diff(minD,'day') + 1
  // Una data sbagliata su una fase (es. anno digitato male) può far esplodere il range
  // a decine di migliaia di giorni: il PDF impiegherebbe minuti o si pianterebbe il tab.
  // Meglio avvisare e fermarsi che generare un documento inutilizzabile.
  if (totalDays > 1830 || totalDays < 1) {
    toast.error('Intervallo di date delle fasi troppo ampio o non valido — controlla le date di inizio/fine prima di esportare')
    return
  }
  const toX = d => d ? GANTT_X + Math.max(0, Math.min(GANTT_W, (dayjs(d).diff(minD,'day') / totalDays) * GANTT_W)) : null
  // linea "oggi" solo se oggi cade dentro il periodo dei lavori
  const todayX = (oggi.isBefore(minD) || oggi.isAfter(maxD)) ? -1
    : GANTT_X + (oggi.diff(minD,'day') / totalDays) * GANTT_W

  const dayW = GANTT_W / totalDays

  // ── Helper: header grande (prima pagina di ogni sezione) ──
  const drawBigHeader = (titolo, offsetX) => {
    doc.setFillColor(...DARK)
    doc.rect(0, 0, PW, HEADER_H, 'F')
    doc.setFillColor(...ORANGE)
    doc.rect(0, HEADER_H - 1.5, PW, 1.5, 'F')
    doc.setFontSize(11)
    doc.setFont('helvetica', 'bold')
    doc.setTextColor(...ORANGE)
    doc.text('STEELEX', ML, HEADER_H - 5.5)
    doc.setFontSize(9)
    doc.setFont('helvetica', 'normal')
    doc.setTextColor(255, 255, 255)
    doc.text(titolo, ML + offsetX, HEADER_H - 5.5)
    doc.setFontSize(7.5)
    doc.setTextColor(180, 180, 180)
    doc.text(`Generato il ${dayjs().format('DD/MM/YYYY')}`, PW - MR, HEADER_H - 5.5, { align: 'right' })
  }

  // ── Helper: header compatto per le pagine di continuazione ──
  const drawContHeader = (titolo, offsetX) => {
    doc.setFillColor(...DARK); doc.rect(0, 0, PW, 8, 'F')
    doc.setFontSize(7); doc.setFont('helvetica', 'bold'); doc.setTextColor(...ORANGE)
    doc.text('STEELEX', ML, 5.5)
    doc.setFont('helvetica', 'normal'); doc.setTextColor(200, 200, 200)
    doc.text(`${titolo} (continua)`, ML + offsetX, 5.5)
    doc.setFillColor(...ORANGE); doc.rect(0, 7.5, PW, 0.5, 'F')
  }

  // ── Helper: asse temporale (mesi + giorni) — ripetuto su ogni pagina del Gantt ──
  const drawAxis = (y) => {
    // Sfondo header asse
    doc.setFillColor(...DARK)
    doc.rect(ML, y, LABEL_W, AXIS1_H + AXIS2_H, 'F')
    doc.setFillColor(...DARK)
    doc.rect(GANTT_X, y, GANTT_W + PCT_W, AXIS1_H, 'F')

    // Label "FASE"
    doc.setFontSize(7)
    doc.setFont('helvetica', 'bold')
    doc.setTextColor(180, 180, 180)
    doc.text('FASE', ML + 2, y + AXIS1_H - 1.5)

    // Riga 1: mesi
    let mesiCur = minD.startOf('month')
    while (mesiCur.isBefore(maxD) || mesiCur.isSame(maxD, 'month')) {
      const x1 = GANTT_X + Math.max(0, (mesiCur.diff(minD,'day') / totalDays) * GANTT_W)
      const x2 = GANTT_X + Math.min(GANTT_W, (mesiCur.add(1,'month').diff(minD,'day') / totalDays) * GANTT_W)
      if (x2 > GANTT_X && x1 < GANTT_X + GANTT_W) {
        doc.setDrawColor(80, 80, 80)
        doc.setLineWidth(0.3)
        doc.line(x1, y, x1, y + AXIS1_H)
        doc.setFontSize(6.5)
        doc.setFont('helvetica', 'bold')
        doc.setTextColor(255, 255, 255)
        const label = mesiCur.format('MMM YYYY').toUpperCase()
        doc.text(label, Math.max(x1 + 1, GANTT_X + 1), y + AXIS1_H - 1.5, { maxWidth: Math.max(x2 - x1 - 2, 4) })
      }
      mesiCur = mesiCur.add(1,'month')
    }

    // Riga 2: giorni
    const dy = y + AXIS1_H
    doc.setFillColor(...LIGHT)
    doc.rect(GANTT_X, dy, GANTT_W + PCT_W, AXIS2_H, 'F')
    doc.setFillColor(240, 240, 240)
    doc.rect(ML, dy, LABEL_W, AXIS2_H, 'F')

    for (let i = 0; i < totalDays; i++) {
      const d = minD.add(i, 'day')
      const gx = GANTT_X + i * dayW
      const isWeekend = d.day() === 0 || d.day() === 6
      const isMonday  = d.day() === 1
      const isFirst   = d.date() === 1
      // Sfondo weekend
      if (isWeekend) {
        doc.setFillColor(220, 220, 225)
        doc.rect(gx, dy, dayW, AXIS2_H, 'F')
      }
      // Linea verticale: più spessa il lunedì e il primo del mese
      doc.setDrawColor(isFirst ? 80 : isMonday ? 150 : 210, isFirst ? 80 : isMonday ? 150 : 210, isFirst ? 100 : isMonday ? 160 : 215)
      doc.setLineWidth(isFirst ? 0.5 : isMonday ? 0.3 : 0.1)
      doc.line(gx, dy, gx, dy + AXIS2_H)
      // Numero giorno: tutti se le celle sono larghe, altrimenti solo i lunedì
      if (dayW >= 2 || isMonday) {
        doc.setFontSize(4.5)
        doc.setFont('helvetica', isMonday ? 'bold' : 'normal')
        doc.setTextColor(isWeekend ? 160 : isMonday ? 60 : 100, isWeekend ? 160 : isMonday ? 60 : 100, isWeekend ? 165 : isMonday ? 70 : 110)
        doc.text(`${d.date()}`, gx + dayW / 2, dy + AXIS2_H - 1, { align: 'center' })
      }
    }

    // Label "oggi" sulla riga giorni
    if (todayX >= GANTT_X && todayX <= GANTT_X + GANTT_W) {
      doc.setFontSize(5)
      doc.setFont('helvetica', 'bold')
      doc.setTextColor(...DARK)
      doc.text('oggi', Math.min(todayX + 0.7, GANTT_X + GANTT_W - 5), dy + 2.2)
    }

    return dy + AXIS2_H
  }

  // ── Helper: chiusura pagina Gantt — linea "oggi" e bordo esterno ──
  const chiudiPaginaGantt = (topY, bottomY) => {
    if (todayX >= GANTT_X && todayX <= GANTT_X + GANTT_W) {
      doc.setDrawColor(...DARK)
      doc.setLineWidth(0.5)
      doc.line(todayX, topY + AXIS1_H, todayX, bottomY)
    }
    doc.setDrawColor(180, 180, 180)
    doc.setLineWidth(0.3)
    doc.rect(ML, topY, LABEL_W + GANTT_W + PCT_W, bottomY - topY)
  }

  // ── Pagina 1 del Gantt ──
  drawBigHeader(`CRONOPROGRAMMA — ${(cantiere?.nome || '').toUpperCase()}`, 28)
  let axisTop = MT + HEADER_H
  let rowY = drawAxis(axisTop)

  const pageBottom = PH - MB - FOOTER_H
  const salMap = Object.fromEntries(salList.map(s => [s.id, s]))

  fasi.forEach((f, fi) => {
    doc.setFontSize(6.5); doc.setFont('helvetica','normal')
    const lineH = doc.getLineHeight() / doc.internal.scaleFactor
    const nomeLines = doc.splitTextToSize(f.nome || '', LABEL_W - 8)
    // Artigiano di riferimento su una riga aggiuntiva (troncato alla larghezza colonna)
    const artLine = f.artigiano_nome ? doc.splitTextToSize(f.artigiano_nome, LABEL_W - 8)[0] : null
    const rowH = Math.max(ROW_H, 2 + (nomeLines.length + (artLine ? 1 : 0)) * lineH + 2)

    if (fi > 0 && rowY + rowH > pageBottom) {
      // Chiudi la pagina corrente e riparti con l'asse temporale
      chiudiPaginaGantt(axisTop, rowY)
      doc.addPage()
      drawContHeader(`CRONOPROGRAMMA — ${(cantiere?.nome||'').toUpperCase()}`, 22)
      axisTop = 11
      rowY = drawAxis(axisTop)
    }

    const isEven = fi % 2 === 0
    if (isEven) {
      doc.setFillColor(248,250,252)
      doc.rect(ML, rowY, LABEL_W + GANTT_W + PCT_W, rowH, 'F')
    }

    doc.setDrawColor(220,220,220); doc.setLineWidth(0.15)
    doc.line(ML, rowY + rowH, ML + LABEL_W + GANTT_W + PCT_W, rowY + rowH)

    const col = f.colore || '#94a3b8'
    const rgb = col.match(/\w\w/g)?.map(x => parseInt(x,16)) || [148,163,184]
    doc.setFillColor(...rgb)
    doc.roundedRect(ML + 1, rowY + 2, 3, 3, 0.5, 0.5, 'F')
    doc.setFontSize(6.5); doc.setFont('helvetica','normal'); doc.setTextColor(...DARK)
    doc.text(nomeLines, ML + 5.5, rowY + 2 + lineH * 0.8)
    if (artLine) {
      doc.setFontSize(5.5); doc.setTextColor(...GRAY)
      doc.text(artLine, ML + 5.5, rowY + 2 + lineH * 0.8 + nomeLines.length * lineH)
    }

    for (let di = 0; di < totalDays; di++) {
      const dg = minD.add(di, 'day')
      const gx = GANTT_X + di * dayW
      const isWeekend2 = dg.day() === 0 || dg.day() === 6
      const isMonday2  = dg.day() === 1
      const isFirst2   = dg.date() === 1
      if (isWeekend2) { doc.setFillColor(240,240,244); doc.rect(gx, rowY, dayW, rowH, 'F') }
      doc.setDrawColor(isFirst2?140:isMonday2?180:225, isFirst2?140:isMonday2?180:225, isFirst2?160:isMonday2?190:228)
      doc.setLineWidth(isFirst2?0.4:isMonday2?0.2:0.1)
      doc.line(gx, rowY, gx, rowY + rowH)
    }

    // La data di fine è inclusiva: la barra copre tutto l'ultimo giorno (+1)
    const fineFase = f.data_fine_prevista || f.data_fine_reale
    const xS = toX(f.data_inizio)
    const xE = fineFase ? toX(dayjs(fineFase).add(1, 'day')) : null
    if (xS !== null && xE !== null && xE > xS) {
      const barH = Math.min(rowH - BAR_PAD*2, ROW_H - BAR_PAD*2)
      const barY = rowY + (rowH - barH) / 2
      doc.setFillColor(...rgb)
      doc.roundedRect(xS, barY, Math.max(xE-xS,0.5), barH, 0.8, 0.8, 'F')
      if (f.percentuale > 0) {
        const darkRgb = rgb.map(c => Math.max(0, c-50))
        doc.setFillColor(...darkRgb)
        doc.roundedRect(xS, barY, (xE-xS)*f.percentuale/100, barH, 0.8, 0.8, 'F')
      }
      if (xE-xS > 10) {
        doc.setFontSize(5); doc.setFont('helvetica','bold'); doc.setTextColor(255,255,255)
        doc.text(`${f.percentuale}%`, xS+(xE-xS)/2, rowY+rowH/2+1, { align:'center' })
      }
    }

    const sal = f.sal_id ? salMap[f.sal_id] : null
    if (sal?.data) {
      const salX = toX(sal.data)
      if (salX && salX >= GANTT_X && salX <= GANTT_X+GANTT_W) {
        doc.setFillColor(59,130,246); doc.setLineWidth(0)
        const cx=salX, cy=rowY+rowH/2
        doc.lines([[1.5,-1.5],[1.5,1.5],[-1.5,1.5],[-1.5,-1.5]], cx-1.5, cy, [1,1], 'F', true)
      }
    }

    const statoCol = STATO_COLORS[f.stato] || [148,163,184]
    doc.setTextColor(...statoCol); doc.setFontSize(5.5); doc.setFont('helvetica','bold')
    doc.text(`${f.percentuale}%`, ML+LABEL_W+GANTT_W+PCT_W/2, rowY+rowH/2+1, { align:'center' })

    rowY += rowH
  })

  // Chiusura ultima pagina del Gantt (linea oggi + bordo)
  chiudiPaginaGantt(axisTop, rowY)

  // ── Legenda stati — sotto l'ultima riga ──
  let legY = rowY + 4
  if (legY + 9 > pageBottom) {
    doc.addPage()
    drawContHeader(`CRONOPROGRAMMA — ${(cantiere?.nome||'').toUpperCase()}`, 22)
    legY = 13
  }
  doc.setFontSize(6); doc.setFont('helvetica', 'bold'); doc.setTextColor(...GRAY)
  doc.text('STATI:', ML, legY + 4)
  let lx = ML + 12
  Object.entries(STATO_LABEL).forEach(([k, label]) => {
    const c = STATO_COLORS[k] || [200,200,200]
    doc.setFillColor(...c)
    doc.roundedRect(lx, legY + 1.5, 3, 3, 0.5, 0.5, 'F')
    doc.setFontSize(6); doc.setFont('helvetica', 'normal'); doc.setTextColor(...DARK)
    doc.text(label, lx + 4.5, legY + 4)
    lx += 4.5 + doc.getTextWidth(label) + 4
  })

  // Legenda SAL
  if (salList.some(s => s.data)) {
    doc.setFillColor(59, 130, 246)
    doc.lines([[1.5,-1.5],[1.5,1.5],[-1.5,1.5],[-1.5,-1.5]], lx + 1.5, legY + 3, [1,1], 'F', true)
    doc.setFontSize(6); doc.setFont('helvetica','normal'); doc.setTextColor(...DARK)
    doc.text('Milestone SAL', lx + 4.5, legY + 4)
  }

  // ── FOGLIO 2: ELENCO FASI CON PERIODO ──────────────────────────────────────
  doc.addPage()
  drawBigHeader(`ELENCO FASI — ${(cantiere?.nome||'').toUpperCase()}`, 34)

  const T = { x: ML, y: MT + HEADER_H + 4, rH: 7 }
  const COL = { n: 8, nome: 78, dal: 30, al: 30, gg: 16, stato: 26, pct: 12, artigiano: 34, note: 0 }
  COL.note = PW - MR - ML - COL.n - COL.nome - COL.dal - COL.al - COL.gg - COL.stato - COL.pct - COL.artigiano

  // ── Helper: header colonne tabella — ripetuto su ogni pagina ──
  const drawTableHeader = (y) => {
    doc.setFillColor(...DARK)
    doc.rect(T.x, y, PW - ML - MR, T.rH, 'F')
    doc.setFontSize(6); doc.setFont('helvetica','bold'); doc.setTextColor(200,200,200)
    let hx = T.x + 2
    doc.text('#', hx, y + T.rH - 2); hx += COL.n
    doc.text('FASE', hx, y + T.rH - 2); hx += COL.nome
    doc.text('DAL', hx, y + T.rH - 2); hx += COL.dal
    doc.text('AL', hx, y + T.rH - 2); hx += COL.al
    doc.text('GG', hx, y + T.rH - 2); hx += COL.gg
    doc.text('STATO', hx, y + T.rH - 2); hx += COL.stato
    doc.text('%', hx, y + T.rH - 2); hx += COL.pct
    doc.text('ARTIGIANO', hx, y + T.rH - 2); hx += COL.artigiano
    doc.text('NOTE', hx, y + T.rH - 2)
  }

  drawTableHeader(T.y)
  let tableTop = T.y
  let cx = 0
  let fy = T.y + T.rH
  const fmtD = d => d ? dayjs(d).format('DD/MM/YY') : '—'
  const BASE_H = 7

  fasi.forEach((f, i) => {
    doc.setFontSize(6.5); doc.setFont('helvetica','normal')
    const lineH = doc.getLineHeight() / doc.internal.scaleFactor
    const nomeLines = doc.splitTextToSize(f.nome || '', COL.nome - 6)
    const noteLines = f.note ? doc.splitTextToSize(f.note, COL.note - 2) : []
    const artigianoLines = f.artigiano_nome ? doc.splitTextToSize(f.artigiano_nome, COL.artigiano - 2) : []
    const maxLines = Math.max(nomeLines.length, noteLines.length, artigianoLines.length, 1)
    const rowH = Math.max(BASE_H, 2.5 + maxLines * lineH + 1.5)

    if (fy + rowH > PH - MB - FOOTER_H) {
      // Chiudi il bordo della pagina corrente e riparti con l'header colonne
      doc.setDrawColor(180,180,180); doc.setLineWidth(0.3)
      doc.rect(T.x, tableTop, PW-ML-MR, fy - tableTop)
      doc.addPage()
      drawContHeader(`ELENCO FASI — ${(cantiere?.nome||'').toUpperCase()}`, 28)
      tableTop = 11
      drawTableHeader(tableTop)
      fy = tableTop + T.rH
    }

    const isEven = i % 2 === 0
    if (isEven) { doc.setFillColor(248,250,252); doc.rect(T.x, fy, PW-ML-MR, rowH, 'F') }

    const col = f.colore || '#94a3b8'
    const rgb = col.match(/\w\w/g)?.map(x => parseInt(x,16)) || [148,163,184]

    const xDal = T.x + 2 + COL.n + COL.nome
    doc.setFillColor(...rgb.map(c => Math.min(255, Math.round(c * 0.15 + 255 * 0.85))))
    doc.rect(xDal - 1, fy + 0.5, COL.dal + COL.al - 1, rowH - 1, 'F')

    const textY = fy + 2.5 + lineH * 0.8

    doc.setFontSize(6.5); doc.setFont('helvetica','normal'); doc.setTextColor(...DARK)
    cx = T.x + 2
    doc.text(`${i+1}`, cx, textY); cx += COL.n

    doc.setFillColor(...rgb)
    doc.roundedRect(cx, fy + 2, 2.5, 2.5, 0.4, 0.4, 'F')
    doc.setFont('helvetica', f.stato === 'completata' ? 'bold' : 'normal')
    doc.text(nomeLines, cx + 4, textY)
    cx += COL.nome

    doc.setFont('helvetica','bold'); doc.setTextColor(...rgb.map(c => Math.max(0, c - 40)))
    doc.text(fmtD(f.data_inizio), cx, textY); cx += COL.dal
    doc.text(fmtD(f.data_fine_prevista), cx, textY); cx += COL.al

    const gg = f.data_inizio && f.data_fine_prevista
      ? dayjs(f.data_fine_prevista).diff(dayjs(f.data_inizio), 'day') + 1 : null
    doc.setFont('helvetica','normal'); doc.setTextColor(...DARK)
    doc.text(gg ? `${gg}gg` : '—', cx, textY); cx += COL.gg

    const statoC = STATO_COLORS[f.stato] || [148,163,184]
    doc.setTextColor(...statoC)
    doc.text(STATO_LABEL[f.stato] || f.stato, cx, textY); cx += COL.stato

    doc.setTextColor(...DARK)
    doc.text(`${f.percentuale}%`, cx, textY); cx += COL.pct

    if (artigianoLines.length > 0) doc.text(artigianoLines, cx, textY)
    cx += COL.artigiano

    if (noteLines.length > 0) doc.text(noteLines, cx, textY)

    doc.setDrawColor(220,220,220); doc.setLineWidth(0.1)
    doc.line(T.x, fy + rowH, T.x + PW - ML - MR, fy + rowH)
    fy += rowH
  })

  doc.setDrawColor(180,180,180); doc.setLineWidth(0.3)
  doc.rect(T.x, tableTop, PW-ML-MR, fy - tableTop)

  // ── Footer con numero pagina su tutte le pagine ──
  const nPag = doc.getNumberOfPages()
  for (let p = 1; p <= nPag; p++) {
    doc.setPage(p)
    doc.setFontSize(6); doc.setFont('helvetica','normal'); doc.setTextColor(180,180,180)
    doc.text('STEELEX Cantieri — Documento generato automaticamente', ML, PH-3)
    doc.text(`Pag. ${p} di ${nPag}`, PW-MR, PH-3, { align: 'right' })
  }

  doc.save(`gantt-${(cantiere?.nome||'cantiere').replace(/\s+/g,'-').toLowerCase()}-${dayjs().format('YYYY-MM-DD')}.pdf`)
  toast.success('PDF esportato!')
}

const STATO_FASE = {
  pianificata:  { label: 'Pianificata',  color: '#94a3b8', bg: 'bg-gray-100 text-gray-600',   icon: Clock       },
  in_corso:     { label: 'In Corso',     color: '#3b82f6', bg: 'bg-blue-100 text-blue-700',   icon: Clock       },
  completata:   { label: 'Completata',   color: '#22c55e', bg: 'bg-green-100 text-green-700', icon: CheckCircle2},
  in_ritardo:   { label: 'In Ritardo',   color: '#ef4444', bg: 'bg-red-100 text-red-700',     icon: AlertTriangle},
  sospesa:      { label: 'Sospesa',      color: '#f59e0b', bg: 'bg-yellow-100 text-yellow-700',icon: PauseCircle },
}

const COLORI_PRESET = ['#1C1C1C','#3b82f6','#22c55e','#ef4444','#8b5cf6','#f59e0b','#06b6d4','#ec4899','#6b7280']
const CATEGORIE = ['lavorazione','fornitura','collaudo','amministrativo','impianti','struttura','finiture']

const fmtD = d => d ? dayjs(d).format('DD/MM') : '—'
const fmtDFull = d => d ? dayjs(d).format('DD/MM/YYYY') : '—'

export default function GanttTab({ cantiereId, cantiere }) {
  const { utente } = useAuth()
  const qc = useQueryClient()
  const canWrite = ['admin','capo_cantiere','capo_cantiere_sub','direzione_lavori'].includes(utente?.ruolo)
  const canValidaComputo = ['admin','capo_cantiere','amministrazione'].includes(utente?.ruolo)
  const [showForm, setShowForm] = useState(false)
  const [editId, setEditId] = useState(null)
  const [vista, setVista] = useState(() => window.innerWidth < 640 ? 'lista' : 'gantt')
  const [tooltipFase, setTooltipFase] = useState(null) // fase selezionata nel Gantt
  const [form, setForm] = useState({ nome:'', categoria:'lavorazione', colore:'#1C1C1C', data_inizio:'', data_fine_prevista:'', sal_id:'', artigiano_id:'', percentuale:0, stato:'pianificata', note:'', visibile_cliente: false })
  const setF = (k,v) => setForm(f => ({...f, [k]:v}))
  const [importando, setImportando] = useState(false)
  const [fasiImportate, setFasiImportate] = useState(null)
  // Conferma eliminazione (no confirm() nativo — non funziona su iOS PWA)
  const [confirmDialog, setConfirmDialog] = useState(null) // { ids: [], testo: '' }

  const { data: fasi = [], isLoading, isError, error } = useQuery(
    ['fasi', cantiereId],
    () => api.get(`/cantieri/${cantiereId}/fasi`).then(r => r.data),
    { staleTime: 0, retry: 1 }
  )
  const { data: salList = [] } = useQuery(
    ['sal', cantiereId],
    () => api.get(`/cantieri/${cantiereId}/sal`).then(r => r.data),
    { staleTime: 0, retry: 1, enabled: canValidaComputo }
  )
  // Rubrica artigiani per l'assegnazione delle fasi
  const { data: artigiani = [] } = useQuery(
    ['artigiani'],
    () => api.get('/artigiani').then(r => r.data),
    { staleTime: 5 * 60 * 1000, retry: 1, enabled: canWrite }
  )

  const createMutation = useMutation(
    d => api.post(`/cantieri/${cantiereId}/fasi`, d),
    { onSuccess: () => { qc.invalidateQueries(['fasi', cantiereId]); qc.invalidateQueries(['aggiornamenti-cliente', cantiereId]); chiudiForm(); toast.success('Fase aggiunta!') },
      onError: e => toast.error(e.response?.data?.detail || 'Errore') }
  )
  const updateMutation = useMutation(
    ({ id, data }) => api.put(`/cantieri/${cantiereId}/fasi/${id}`, data),
    { onSuccess: (_, variables) => {
        qc.invalidateQueries(['fasi', cantiereId])
        qc.invalidateQueries(['aggiornamenti-cliente', cantiereId])
        chiudiForm()
        if (variables.data?.visibile_cliente === true) toast.success('👁 Fase condivisa con il cliente')
        else if (variables.data?.visibile_cliente === false && Object.keys(variables.data).length === 1) toast.success('Fase nascosta al cliente')
        else toast.success('Aggiornato')
      },
      onError: e => toast.error(e.response?.data?.detail || 'Errore') }
  )
  const deleteMutation = useMutation(
    id => api.delete(`/cantieri/${cantiereId}/fasi/${id}`),
    { onSuccess: () => { qc.invalidateQueries(['fasi', cantiereId]); toast.success('Eliminata') } }
  )
  const reorderMutation = useMutation(
    items => api.patch(`/cantieri/${cantiereId}/fasi/riordina`, items),
    { onSuccess: () => qc.invalidateQueries(['fasi', cantiereId]) }
  )

  // ─── Fasi proposte dal computo (validazione admin / capo cantiere) ───
  const { data: propComputo } = useQuery(
    ['fasi-proposte-computo', cantiereId],
    () => api.get(`/cantieri/${cantiereId}/fasi/proposte-computo`).then(r => r.data),
    { staleTime: 30 * 1000, retry: 1, enabled: canValidaComputo },
  )
  const [pannelloComputo, setPannelloComputo] = useState(false)
  const [selComputo, setSelComputo] = useState({})   // { [idx]: {sel, data_inizio, data_fine_prevista} }
  const apriPannelloComputo = () => {
    const init = {}
    ;(propComputo?.proposte || []).forEach((p, i) => {
      if (!p.gia_presente) init[i] = { sel: true, data_inizio: '', data_fine_prevista: '' }
    })
    setSelComputo(init)
    setPannelloComputo(true)
  }
  const applicaFasiComputoMut = useMutation(
    (righe) => api.post(`/cantieri/${cantiereId}/fasi/da-computo`, righe),
    {
      onSuccess: (r) => {
        qc.invalidateQueries(['fasi', cantiereId])
        qc.invalidateQueries(['fasi-proposte-computo', cantiereId])
        setPannelloComputo(false)
        toast.success(`${r.data.length} fasi aggiunte al cronoprogramma`)
      },
      onError: e => toast.error(e.response?.data?.detail || 'Errore'),
    },
  )
  const confermaFasiComputo = () => {
    const proposte = propComputo?.proposte || []
    const righe = Object.entries(selComputo)
      .filter(([, v]) => v.sel)
      .map(([i, v]) => {
        const p = proposte[i]
        return {
          nome: p.nome, categoria: p.categoria, colore: p.colore,
          data_inizio: v.data_inizio || null,
          data_fine_prevista: v.data_fine_prevista || null,
        }
      })
    if (!righe.length) { toast.error('Seleziona almeno una fase'); return }
    applicaFasiComputoMut.mutate(righe)
  }

  const chiudiForm = () => { setShowForm(false); setEditId(null); setForm({ nome:'',categoria:'lavorazione',colore:'#1C1C1C',data_inizio:'',data_fine_prevista:'',sal_id:'',artigiano_id:'',percentuale:0,stato:'pianificata',note:'',visibile_cliente:false }) }

  // Elimina con dialogo React (no confirm() nativo — bloccato su iOS PWA)
  const richiediElimina = (ids, testo) => setConfirmDialog({ ids: Array.isArray(ids) ? ids : [ids], testo: testo || 'Eliminare questa fase?' })
  const confermaCancella = () => {
    if (!confirmDialog) return
    confirmDialog.ids.forEach(id => deleteMutation.mutate(id))
    setConfirmDialog(null)
  }

  const importaGanttAI = async (file) => {
    setImportando(true)
    try {
      const fd = new FormData(); fd.append('file', file)
      const r = await api.post(`/cantieri/${cantiereId}/fasi/import-gantt`, fd, { headers: {'Content-Type':'multipart/form-data'}, timeout: 90000 })
      const fasiRicevute = r.data.fasi || []
      if (fasiRicevute.length === 0) { toast.error('Claude non ha trovato fasi nel documento'); return }
      setFasiImportate(fasiRicevute)
      toast.success(`${fasiRicevute.length} fasi trovate — rivedi e clicca "Importa fasi"`)
    } catch(e) {
      toast.error(e.response?.data?.detail || 'Errore import: ' + (e.message || 'sconosciuto'))
    } finally { setImportando(false) }
  }

  const confermaImportGantt = async () => {
    let ok = 0
    for (const f of fasiImportate) {
      try {
        await api.post(`/cantieri/${cantiereId}/fasi`, {
          nome: f.nome,
          categoria: f.categoria || 'lavorazione',
          colore: f.colore || '#1C1C1C',
          ordine: f.ordine || 0,
          data_inizio: f.data_inizio || null,
          data_fine_prevista: f.data_fine_prevista || null,
          percentuale: f.percentuale || 0,
          stato: f.stato || 'pianificata',
          note: f.note || null,
        })
        ok++
      } catch { /* continua con le altre */ }
    }
    qc.invalidateQueries(['fasi', cantiereId])
    setFasiImportate(null)
    toast.success(`${ok} fasi importate nel Gantt!`)
  }

  const apriModifica = (f) => {
    setEditId(f.id)
    setForm({ nome:f.nome, categoria:f.categoria||'lavorazione', colore:f.colore||'#1C1C1C', data_inizio:f.data_inizio||'', data_fine_prevista:f.data_fine_prevista||'', sal_id:f.sal_id||'', artigiano_id:f.artigiano_id||'', percentuale:f.percentuale||0, stato:f.stato||'pianificata', note:f.note||'', visibile_cliente: f.visibile_cliente || false })
    setShowForm(true)
  }

  const salva = () => {
    const payload = { ...form, percentuale: parseFloat(form.percentuale)||0, sal_id: form.sal_id ? parseInt(form.sal_id) : null, artigiano_id: form.artigiano_id ? parseInt(form.artigiano_id) : null, data_inizio: form.data_inizio||null, data_fine_prevista: form.data_fine_prevista||null }
    if (editId) updateMutation.mutate({ id: editId, data: payload })
    else createMutation.mutate(payload)
  }

  if (isLoading) return <div className="text-center py-8 text-gray-400">Caricamento...</div>
  if (isError) return <div className="card text-center py-8 text-red-500">⚠️ Errore caricamento fasi: {error?.response?.data?.detail || error?.message || 'Errore sconosciuto'}</div>

  return (
    <div className="space-y-3">
      {/* Header con vista toggle */}
      <div className="flex items-center justify-between gap-2">
        <div className="flex gap-1 bg-gray-100 rounded-lg p-1">
          <button onClick={() => setVista('gantt')} className={`flex items-center gap-1.5 min-h-[36px] px-3 py-1.5 rounded-md text-xs font-semibold transition-colors ${vista==='gantt' ? 'bg-white shadow-sm text-steelex-orange' : 'text-gray-500'}`}>
            <BarChart2 size={14} /> Gantt
          </button>
          <button onClick={() => setVista('lista')} className={`flex items-center gap-1.5 min-h-[36px] px-3 py-1.5 rounded-md text-xs font-semibold transition-colors ${vista==='lista' ? 'bg-white shadow-sm text-steelex-orange' : 'text-gray-500'}`}>
            <List size={14} /> Lista
          </button>
        </div>
        <div className="flex gap-2">
          <button
            onClick={() => esportaGanttPDF(fasi, salList, cantiere)}
            disabled={fasi.length === 0}
            className="flex items-center gap-1.5 py-2 px-3 rounded-xl text-sm font-medium bg-gray-700 text-white hover:bg-gray-800 disabled:opacity-40 transition-colors">
            <FileDown size={14} /> PDF
          </button>
          {canWrite && (
          <div className="flex gap-2">
            <label className={`flex items-center gap-1.5 py-2 px-3 rounded-xl text-sm font-medium cursor-pointer transition-colors ${importando ? 'bg-purple-100 text-purple-400' : 'bg-purple-600 text-white hover:bg-purple-700'}`}
              title="Importa Gantt da Excel, CSV, PDF o foto — Claude interpreta le fasi automaticamente">
              {importando ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />}
              {importando ? '...' : 'Importa AI'}
              <input type="file" accept=".xlsx,.xls,.csv,.pdf,.png,.jpg,.jpeg,.webp" className="hidden"
                disabled={importando}
                onChange={e => e.target.files[0] && importaGanttAI(e.target.files[0])} />
            </label>
            <button onClick={() => { setShowForm(true); setEditId(null) }} className="btn-primary flex items-center gap-1.5 py-2 px-3 text-sm">
              <Plus size={16} /> Fase
            </button>
          </div>
        )}
        </div>
      </div>

      {/* Banner: il computo ha voci non ancora nel cronoprogramma */}
      {canValidaComputo && propComputo?.n_nuove > 0 && !pannelloComputo && (
        <div className="card border-2 border-steelex-orange/40 bg-orange-50/40 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <ClipboardList size={16} className="text-steelex-orange shrink-0" />
            <p className="text-sm text-gray-700">
              Il computo {propComputo.computo?.numero ? <b>{propComputo.computo.numero}</b> : ''} ha{' '}
              <b>{propComputo.n_nuove}</b> {propComputo.n_nuove === 1 ? 'voce non ancora' : 'voci non ancora'} nel cronoprogramma.
            </p>
          </div>
          <button onClick={apriPannelloComputo}
            className="btn-primary text-sm py-1.5 px-3 whitespace-nowrap shrink-0">Rivedi e aggiungi</button>
        </div>
      )}

      {/* Pannello validazione fasi dal computo */}
      {pannelloComputo && (
        <div className="card border-2 border-steelex-orange/50 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <ClipboardList size={16} className="text-steelex-orange" />
              <h3 className="font-bold text-gray-900">Fasi dal computo — validazione</h3>
            </div>
            <button onClick={() => setPannelloComputo(false)} className="text-gray-400 hover:text-gray-600"><X size={16} /></button>
          </div>
          <p className="text-xs text-gray-500 bg-gray-50 rounded-lg p-2">
            Spunta le voci da aggiungere al cronoprogramma. Le fasi già presenti non sono elencate.
            Puoi impostare le date ora o dopo, trascinandole nel Gantt.
          </p>
          <div className="max-h-80 overflow-y-auto divide-y divide-gray-100">
            {(propComputo?.proposte || []).map((p, i) => {
              if (p.gia_presente) return null
              const row = selComputo[i] || { sel: false }
              return (
                <div key={i} className="py-2 flex items-start gap-2">
                  <input type="checkbox" className="mt-1 accent-steelex-orange" checked={!!row.sel}
                    onChange={e => setSelComputo(s => ({ ...s, [i]: { ...row, sel: e.target.checked } }))} />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="w-2.5 h-2.5 rounded-sm shrink-0" style={{ background: p.colore }} />
                      <p className="text-sm text-gray-900 truncate">{p.nome}</p>
                      <span className="text-[10px] text-gray-400 shrink-0">{p.categoria}</span>
                    </div>
                    {row.sel && (
                      <div className="flex gap-2 mt-1.5">
                        <input type="date" className="border border-gray-200 rounded px-2 py-1 text-xs"
                          value={row.data_inizio || ''} title="Inizio"
                          onChange={e => setSelComputo(s => ({ ...s, [i]: { ...row, data_inizio: e.target.value } }))} />
                        <input type="date" className="border border-gray-200 rounded px-2 py-1 text-xs"
                          value={row.data_fine_prevista || ''} title="Fine prevista"
                          onChange={e => setSelComputo(s => ({ ...s, [i]: { ...row, data_fine_prevista: e.target.value } }))} />
                      </div>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
          <div className="flex justify-between items-center pt-1 border-t border-gray-100">
            <span className="text-xs text-gray-500">
              {Object.values(selComputo).filter(v => v.sel).length} selezionate
            </span>
            <div className="flex gap-2">
              <button onClick={() => setPannelloComputo(false)} className="btn-secondary text-sm py-1.5 px-3">Annulla</button>
              <button onClick={confermaFasiComputo} disabled={applicaFasiComputoMut.isLoading}
                className="btn-primary text-sm py-1.5 px-3 flex items-center gap-1">
                {applicaFasiComputoMut.isLoading ? <Loader2 size={14} className="animate-spin" /> : <CheckCircle2 size={14} />}
                Aggiungi al Gantt
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Modale anteprima fasi importate */}
      {fasiImportate && (
        <div className="card border-2 border-purple-300 space-y-3">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles size={16} className="text-purple-600" />
              <h3 className="font-bold text-purple-900">Claude ha trovato {fasiImportate.length} fasi</h3>
            </div>
            <button onClick={() => setFasiImportate(null)} className="text-gray-400 hover:text-gray-600"><X size={16} /></button>
          </div>
          <p className="text-xs text-purple-600 bg-purple-50 rounded-lg p-2">
            Rivedi le fasi estratte. Verranno aggiunte al Gantt esistente — puoi modificarle dopo la conferma.
          </p>
          <div className="max-h-72 overflow-y-auto space-y-1.5">
            {fasiImportate.map((f, i) => (
              <div key={i} className="flex items-center gap-2 py-1.5 border-b border-gray-100">
                <div className="w-3 h-3 rounded-sm flex-shrink-0" style={{ background: f.colore || '#ccc' }} />
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-medium text-gray-900 truncate">{f.nome}</p>
                  <p className="text-xs text-gray-400">{f.categoria} · {f.data_inizio || '?'} → {f.data_fine_prevista || '?'}</p>
                </div>
                <div className="flex-shrink-0 text-right">
                  <span className="text-xs font-semibold text-steelex-orange">{f.percentuale}%</span>
                  {f.stato && f.stato !== 'pianificata' && (
                    <p className="text-xs text-gray-400">{f.stato}</p>
                  )}
                </div>
              </div>
            ))}
          </div>
          <div className="pt-1 border-t border-purple-100 flex justify-between items-center">
            <p className="text-xs text-gray-500">
              Range: {fasiImportate.filter(f=>f.data_inizio).map(f=>f.data_inizio).sort()[0] || '?'}
              {' → '}
              {fasiImportate.filter(f=>f.data_fine_prevista).map(f=>f.data_fine_prevista).sort().at(-1) || '?'}
            </p>
            <div className="flex gap-2">
              <button onClick={() => setFasiImportate(null)} className="btn-secondary text-sm py-1.5 px-3">Scarta</button>
              <button onClick={confermaImportGantt} className="btn-primary text-sm py-1.5 px-3 flex items-center gap-1">
                <CheckCircle2 size={14} /> Importa fasi
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Form fase */}
      {showForm && (
        <div className="card space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="font-bold">{editId ? 'Modifica Fase' : 'Nuova Fase'}</h3>
            <button onClick={chiudiForm}><X size={16} /></button>
          </div>
          <input className="input-field" placeholder="Nome fase *" value={form.nome} onChange={e => setF('nome', e.target.value)} autoFocus />
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Categoria</label>
              <select className="input-field" value={form.categoria} onChange={e => setF('categoria', e.target.value)}>
                {CATEGORIE.map(c => <option key={c} value={c}>{c.charAt(0).toUpperCase()+c.slice(1)}</option>)}
              </select>
            </div>
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Colore</label>
              <div className="flex gap-1 flex-wrap">
                {COLORI_PRESET.map(c => (
                  <button key={c} onClick={() => setF('colore', c)}
                    style={{ background: c, width: 24, height: 24, borderRadius: 6, border: form.colore===c ? '3px solid #1a1a2e' : '2px solid transparent' }} />
                ))}
              </div>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Data inizio</label>
              <input type="date" className="input-field" value={form.data_inizio} onChange={e => setF('data_inizio', e.target.value)} />
            </div>
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Data fine prevista</label>
              <input type="date" className="input-field" value={form.data_fine_prevista} onChange={e => setF('data_fine_prevista', e.target.value)} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Avanzamento %</label>
              <div className="flex items-center gap-2">
                <input type="range" min="0" max="100" step="5" value={form.percentuale} onChange={e => setF('percentuale', e.target.value)} className="flex-1 accent-steelex-orange" />
                <span className="text-sm font-bold text-steelex-orange w-10">{form.percentuale}%</span>
              </div>
            </div>
            <div>
              <label className="text-xs text-gray-500 mb-1 block">Collega a SAL</label>
              <select className="input-field" value={form.sal_id} onChange={e => setF('sal_id', e.target.value)}>
                <option value="">— nessuno —</option>
                {salList.map(s => <option key={s.id} value={s.id}>SAL #{s.numero} — {s.titolo}</option>)}
              </select>
            </div>
          </div>
          {/* Artigiano di riferimento */}
          <div>
            <label className="text-xs text-gray-500 mb-1 block">Artigiano di riferimento</label>
            <select className="input-field" value={form.artigiano_id} onChange={e => setF('artigiano_id', e.target.value)}>
              <option value="">— nessuno —</option>
              {artigiani.map(a => (
                <option key={a.id} value={a.id}>
                  {a.azienda || `${a.nome} ${a.cognome}`}{a.categoria ? ` — ${a.categoria}` : ''}
                </option>
              ))}
            </select>
          </div>
          {/* Note */}
          <div>
            <label className="text-xs text-gray-500 mb-1 block">Note</label>
            <textarea className="input-field resize-none" rows={3} placeholder="Annotazioni, dettagli, riferimenti..."
              value={form.note || ''} onChange={e => setF('note', e.target.value)} />
          </div>
          {/* Visibilità cliente */}
          <label className="flex items-center gap-2 cursor-pointer select-none py-1">
            <input type="checkbox" checked={!!form.visibile_cliente} onChange={e => setF('visibile_cliente', e.target.checked)}
              className="w-4 h-4 accent-steelex-orange" />
            <span className="text-sm text-gray-600">Mostra questa fase al cliente</span>
          </label>

          <div className="flex gap-2">
            <button onClick={chiudiForm} className="btn-secondary flex-1">Annulla</button>
            <button onClick={salva} disabled={!form.nome || createMutation.isLoading || updateMutation.isLoading} className="btn-primary flex-1">
              {createMutation.isLoading || updateMutation.isLoading ? 'Salvataggio...' : editId ? 'Aggiorna' : 'Aggiungi'}
            </button>
          </div>
        </div>
      )}

      {/* ── Dialogo conferma eliminazione (sostituisce confirm() nativo) ── */}
      {confirmDialog && (
        <div className="fixed inset-0 z-50 flex items-end justify-center p-4 bg-black/50" onClick={() => setConfirmDialog(null)}>
          <div className="bg-white rounded-2xl w-full max-w-sm shadow-2xl p-5" onClick={e => e.stopPropagation()}>
            <div className="flex items-center gap-3 mb-4">
              <div className="w-10 h-10 rounded-xl bg-red-100 flex items-center justify-center flex-shrink-0">
                <Trash2 size={18} className="text-red-500" />
              </div>
              <p className="font-semibold text-gray-900">{confirmDialog.testo}</p>
            </div>
            <div className="flex gap-2">
              <button onClick={() => setConfirmDialog(null)} className="btn-secondary flex-1">Annulla</button>
              <button onClick={confermaCancella} className="flex-1 py-2.5 px-4 bg-red-500 hover:bg-red-600 text-white font-semibold rounded-xl transition-colors">
                Elimina
              </button>
            </div>
          </div>
        </div>
      )}

      {fasi.length === 0 ? (
        <div className="card text-center py-10 text-gray-400">
          <Calendar size={36} className="mx-auto mb-2 opacity-30" />
          <p className="font-medium">Nessuna fase pianificata</p>
          <p className="text-xs mt-1">Aggiungi le fasi di lavoro per costruire il cronoprogramma</p>
        </div>
      ) : vista === 'gantt' ? (
        <>
          {window.innerWidth < 640 && (
            <div className="bg-blue-50 border border-blue-200 rounded-xl p-2.5 text-xs text-blue-700 flex items-center justify-between">
              <span>💡 Vista Lista più comoda su smartphone</span>
              <button onClick={() => setVista('lista')} className="font-semibold underline">Passa alla lista</button>
            </div>
          )}
          <GanttChart fasi={fasi} salList={salList} canWrite={canWrite}
            onEdit={apriModifica}
            onDelete={id => richiediElimina(id)}
            onUpdate={(id, data) => updateMutation.mutate({id, data})}
            onReorder={items => reorderMutation.mutate(items)}
            onToggleCliente={(id, val) => updateMutation.mutate({ id, data: { visibile_cliente: val } })}
            tooltipFase={tooltipFase} setTooltipFase={setTooltipFase} />
        </>
      ) : (
        <ListaFasi fasi={fasi} salList={salList} canWrite={canWrite} onEdit={apriModifica}
          onDelete={id => richiediElimina(id)}
          onDeleteMultiple={(ids) => richiediElimina(ids, `Eliminare ${ids.length} fasi selezionate?`)}
          onUpdate={(id, data) => updateMutation.mutate({id, data})}
          onToggleCliente={(id, val) => updateMutation.mutate({ id, data: { visibile_cliente: val } })} />
      )}
    </div>
  )
}

/* ─── DIAGRAMMA DI GANTT ─── */
export function GanttChart({ fasi, salList, canWrite, onEdit, onDelete, onUpdate, onReorder, onToggleCliente, tooltipFase, setTooltipFase }) {
  const oggi = dayjs().startOf('day')
  const [zoom, setZoom] = useState('auto') // 'mesi' | 'settimane' | 'giorni' | 'auto'

  // Calcola range date totale
  const { minData, maxData, totalDays } = useMemo(() => {
    const date = fasi.flatMap(f => [f.data_inizio, f.data_fine_prevista, f.data_fine_reale].filter(Boolean).map(d => dayjs(d)))
    if (date.length === 0) return { minData: oggi.subtract(7,'day'), maxData: oggi.add(60,'day'), totalDays: 67 }
    // Focus sui soli giorni di lavoro: dal primo inizio all'ultima fine delle fasi
    const min = date.reduce((a,b) => a.isBefore(b)?a:b).startOf('day')
    const max = date.reduce((a,b) => a.isAfter(b)?a:b).startOf('day')
    return { minData: min, maxData: max, totalDays: max.diff(min,'day') + 1 }
  }, [fasi])

  // Zoom effettivo: auto sceglie in base alla durata totale
  const zoomEff = zoom === 'auto'
    ? (totalDays <= 45 ? 'giorni' : totalDays <= 150 ? 'settimane' : 'mesi')
    : zoom

  const toPercent = d => d ? Math.max(0, Math.min(100, (dayjs(d).diff(minData,'day') / totalDays) * 100)) : null
  // linea "oggi" solo se oggi cade dentro il periodo dei lavori
  const oggiDentro = !oggi.startOf('day').isBefore(minData) && !oggi.startOf('day').isAfter(maxData)
  const todayPct = oggiDentro ? (oggi.startOf('day').diff(minData,'day') / totalDays) * 100 : null

  // Bande dei mesi (riga 1 header)
  const mesiLabels = useMemo(() => {
    const labels = []
    let cur = minData.startOf('month')
    while (cur.isBefore(maxData) || cur.isSame(maxData, 'month')) {
      const startPct = Math.max(0, (cur.diff(minData,'day') / totalDays) * 100)
      const endPct = Math.min(100, (cur.add(1,'month').diff(minData,'day') / totalDays) * 100)
      if (endPct > 0 && startPct < 100)
        labels.push({ label: cur.format('MMM YYYY'), pct: startPct, widthPct: endPct - startPct })
      cur = cur.add(1,'month')
    }
    return labels
  }, [minData, maxData, totalDays])

  // Bande delle settimane (riga 2 header per zoom 'mesi' e 'settimane')
  const settimaneLabels = useMemo(() => {
    const labels = []
    // Inizia dal lunedì della settimana che contiene minData
    let cur = minData.startOf('week')
    let settN = 1
    let lastMonth = -1
    while (!cur.isAfter(maxData)) {
      const startPct = Math.max(0, (cur.diff(minData,'day') / totalDays) * 100)
      const endPct = Math.min(100, (cur.add(7,'day').diff(minData,'day') / totalDays) * 100)
      if (endPct > 0 && startPct < 100) {
        // reset contatore settimane ad ogni nuovo mese
        if (cur.month() !== lastMonth) { settN = 1; lastMonth = cur.month() }
        labels.push({
          shortLabel: `S${settN}`,
          dateLabel: cur.format('D/M'),
          fullLabel: cur.format('D MMM'),
          pct: startPct,
          widthPct: endPct - startPct,
          isNewMonth: cur.date() <= 7,
        })
        settN++
      }
      cur = cur.add(7,'day')
    }
    return labels
  }, [minData, maxData, totalDays])

  // Singoli giorni (riga 2 header per zoom 'giorni', max 60 giorni visibili)
  const giorniLabels = useMemo(() => {
    if (zoomEff !== 'giorni') return []
    const labels = []
    for (let i = 0; i < totalDays; i++) {
      const d = minData.add(i, 'day')
      const pct = (i / totalDays) * 100
      const isWeekend = d.day() === 0 || d.day() === 6
      labels.push({ label: d.format('D'), dayOfWeek: d.format('dd')[0], pct, isWeekend, isMonday: d.day() === 1 })
    }
    return labels
  }, [minData, totalDays, zoomEff])

  const salMap = Object.fromEntries(salList.map(s => [s.id, s]))
  const [labelW, setLabelW] = useState(160)
  const LABEL_W = labelW
  const labelResizeRef = useRef(null)

  // Larghezza minima area gantt per leggibilità su mobile
  const minGanttPx = useMemo(() => {
    if (zoomEff === 'giorni')    return Math.max(totalDays * 22, 300)
    if (zoomEff === 'settimane') return Math.max(Math.ceil(totalDays / 7) * 48, 300)
    return Math.max(Math.ceil(totalDays / 30) * 80, 300)
  }, [zoomEff, totalDays])
  const minWidth = LABEL_W + 56 + minGanttPx

  // Griglia verticale nel body: settimane o mesi
  const gridLines = zoomEff === 'giorni' ? settimaneLabels : (zoomEff === 'settimane' ? settimaneLabels : mesiLabels)

  // ── DRAG & RESIZE ─────────────────────────────────────────────────────────
  const ganttAreaRef = useRef(null)
  const [dragState, setDragState] = useState(null)
  const [dragPreview, setDragPreview] = useState({})
  // Ref per accesso sincrono dentro i listener (evita stale closure)
  const dragRef = useRef(null)
  const fasiRef = useRef(fasi)
  const dragPreviewRef = useRef({}) // cache live senza triggherare re-render
  const rafRef = useRef(null)       // requestAnimationFrame handle
  // Sort verticale righe
  const sortRef = useRef(null)              // { faseId, startIndex }
  const sortOverRef = useRef(null)          // indice drop target live
  const rowsContainerRef = useRef(null)
  const [sortDrag, setSortDrag] = useState(null)     // { faseId } — per rendering
  const [sortOverIndex, setSortOverIndex] = useState(null)
  const ROW_H = 48
  useEffect(() => { fasiRef.current = fasi }, [fasi])

  const getPxPerDay = () => {
    if (!ganttAreaRef.current) return 10
    return (ganttAreaRef.current.offsetWidth || ganttAreaRef.current.getBoundingClientRect().width) / totalDays
  }

  const startDrag = (e, fase, type) => {
    if (!canWrite) return
    e.preventDefault()
    e.stopPropagation()
    const clientX = e.touches ? e.touches[0].clientX : e.clientX
    // pxPerDay calcolato UNA SOLA VOLTA all'inizio, non ad ogni pixel
    const pxPerDay = getPxPerDay()
    const ds = { type, faseId: fase.id, startX: clientX, pxPerDay, origInizio: fase.data_inizio, origFine: fase.data_fine_prevista || fase.data_fine_reale }
    dragRef.current = ds
    setDragState(ds)
  }

  // Listener registrati UNA sola volta — usano dragRef per leggere lo stato corrente
  useEffect(() => {
    const onMove = (e) => {
      // Sort verticale: ha priorità, gestito prima del drag orizzontale
      const ss = sortRef.current
      if (ss && rowsContainerRef.current) {
        if (e.cancelable) e.preventDefault()
        const clientY = e.touches ? e.touches[0].clientY : e.clientY
        const rect = rowsContainerRef.current.getBoundingClientRect()
        let idx = Math.round((clientY - rect.top) / ROW_H)
        idx = Math.max(0, Math.min(fasiRef.current.length, idx))
        sortOverRef.current = idx
        if (!rafRef.current) {
          rafRef.current = requestAnimationFrame(() => {
            setSortOverIndex(sortOverRef.current)
            rafRef.current = null
          })
        }
        return
      }

      const ds = dragRef.current
      if (!ds) return
      if (e.cancelable) e.preventDefault()
      const clientX = e.touches ? e.touches[0].clientX : e.clientX
      const pxPerDay = ds.pxPerDay
      if (pxPerDay === 0) return
      const deltaDays = Math.round((clientX - ds.startX) / pxPerDay)
      let inizio = ds.origInizio
      let fine   = ds.origFine
      if (ds.type === 'move') {
        inizio = inizio ? dayjs(inizio).add(deltaDays,'day').format('YYYY-MM-DD') : null
        fine   = fine   ? dayjs(fine  ).add(deltaDays,'day').format('YYYY-MM-DD') : null
      } else if (ds.type === 'resize-r') {
        fine = fine ? dayjs(fine).add(deltaDays,'day').format('YYYY-MM-DD') : null
        if (fine && inizio && fine < inizio) fine = inizio
      } else if (ds.type === 'resize-l') {
        inizio = inizio ? dayjs(inizio).add(deltaDays,'day').format('YYYY-MM-DD') : null
        if (inizio && fine && inizio > fine) inizio = fine
      }

      // Aggiorna ref subito (nessun re-render), poi schedula re-render a 60fps
      dragPreviewRef.current = { ...dragPreviewRef.current, [ds.faseId]: { data_inizio: inizio, data_fine_prevista: fine } }
      if (!rafRef.current) {
        rafRef.current = requestAnimationFrame(() => {
          setDragPreview({ ...dragPreviewRef.current })
          rafRef.current = null
        })
      }
    }
    const onUp = () => {
      // Sort verticale
      const ss = sortRef.current
      if (ss) {
        if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = null }
        const overIdx = sortOverRef.current
        if (overIdx !== null && overIdx !== ss.startIndex && overIdx !== ss.startIndex + 1) {
          const newFasi = [...fasiRef.current]
          const [moved] = newFasi.splice(ss.startIndex, 1)
          const insertAt = overIdx > ss.startIndex ? overIdx - 1 : overIdx
          newFasi.splice(insertAt, 0, moved)
          onReorder(newFasi.map((f, i) => ({ id: f.id, ordine: i })))
        }
        sortRef.current = null
        sortOverRef.current = null
        setSortDrag(null)
        setSortOverIndex(null)
        document.body.style.cursor = ''
        document.body.style.userSelect = ''
        return
      }

      const ds = dragRef.current
      if (!ds) return
      // Cancella eventuale frame pendente
      if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = null }
      const preview = dragPreviewRef.current[ds.faseId]
      if (preview) {
        const fase = fasiRef.current.find(f => f.id === ds.faseId)
        const fineOrig = fase?.data_fine_prevista || fase?.data_fine_reale
        if (fase && (preview.data_inizio !== fase.data_inizio || preview.data_fine_prevista !== fineOrig)) {
          onUpdate(ds.faseId, { data_inizio: preview.data_inizio, data_fine_prevista: preview.data_fine_prevista })
        }
      }
      dragPreviewRef.current = {}
      setDragPreview({})
      dragRef.current = null
      setDragState(null)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
    document.addEventListener('touchmove', onMove, { passive: false })
    document.addEventListener('touchend', onUp)
    return () => {
      document.removeEventListener('mousemove', onMove)
      document.removeEventListener('mouseup', onUp)
      document.removeEventListener('touchmove', onMove)
      document.removeEventListener('touchend', onUp)
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Cursore globale durante il drag orizzontale o sort verticale
  useEffect(() => {
    if (!dragState && !sortDrag) return
    document.body.style.cursor = sortDrag ? 'grabbing' : (dragState?.type === 'move' ? 'grabbing' : 'ew-resize')
    document.body.style.userSelect = 'none'
  }, [dragState, sortDrag])

  return (
    <div className="card overflow-hidden p-0">
      {/* Tooltip nome completo al tap (mobile) */}
      {tooltipFase && (
        <div className="mx-3 mt-3 mb-0 bg-fr-dark text-white rounded-xl p-3 flex items-start justify-between gap-2">
          <div className="flex items-center gap-2 flex-1 min-w-0">
            <div className="w-3 h-3 rounded-sm flex-shrink-0 mt-0.5" style={{ background: tooltipFase.colore || '#ccc' }} />
            <div className="flex-1 min-w-0">
              <p className="font-semibold text-sm leading-tight">{tooltipFase.nome}</p>
              <p className="text-xs text-gray-300 mt-0.5">{tooltipFase.categoria} · {fmtDFull(tooltipFase.data_inizio)} → {fmtDFull(tooltipFase.data_fine_prevista)}</p>
              {tooltipFase.artigiano_nome && <p className="text-xs text-gray-300 mt-0.5">👷 {tooltipFase.artigiano_nome}</p>}
              {tooltipFase.note && <p className="text-xs text-gray-400 mt-0.5 italic">{tooltipFase.note}</p>}
            </div>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            {canWrite && (
              <button onClick={() => onToggleCliente(tooltipFase.id, !tooltipFase.visibile_cliente)}
                title={tooltipFase.visibile_cliente ? 'Visibile al cliente — nascondi' : 'Nascosto al cliente — condividi'}
                className={`p-1 rounded transition-colors ${tooltipFase.visibile_cliente ? 'text-blue-300 hover:text-blue-100' : 'text-gray-500 hover:text-blue-300'}`}>
                {tooltipFase.visibile_cliente ? <Eye size={15} /> : <EyeOff size={15} />}
              </button>
            )}
            {canWrite && <button onClick={() => { onEdit(tooltipFase); setTooltipFase(null) }} className="text-xs bg-steelex-orange px-2 py-1 rounded-lg font-medium">Modifica</button>}
            <button onClick={() => setTooltipFase(null)} className="text-gray-400 hover:text-white"><X size={16} /></button>
          </div>
        </div>
      )}

      {/* Zoom selector */}
      <div className="flex items-center gap-1.5 px-3 py-2 bg-gray-50 border-b border-gray-200">
        <span className="text-xs text-gray-400 mr-1">Scala:</span>
        {['giorni','settimane','mesi'].map(z => (
          <button key={z} onClick={() => setZoom(zoom === z ? 'auto' : z)}
            className={`px-2.5 py-1 text-xs rounded-lg font-medium transition-colors border ${
              zoomEff === z ? 'bg-steelex-orange text-white border-steelex-orange' : 'bg-white text-gray-500 border-gray-200 hover:border-gray-300 hover:bg-gray-100'
            }`}>
            {z.charAt(0).toUpperCase() + z.slice(1)}
          </button>
        ))}
        <span className="ml-auto text-xs text-gray-400">{totalDays} giorni tot.</span>
      </div>

      {/* Scroll orizzontale + verticale: header mesi/giorni sticky durante lo scroll */}
      <div className="overflow-x-auto overflow-y-auto" style={{ WebkitOverflowScrolling: 'touch', maxHeight: '75vh' }}>
        <div style={{ minWidth }}>

          {/* ── RIGA 1: MESI — sfondo scuro, testo bianco ───────────────── */}
          {/* IMPORTANTE: w-14 spacer a destra = stesso della colonna % nel corpo */}
          <div className="sticky top-0 z-30 border-b-2 border-gray-400 h-8 flex" style={{ background: '#1e293b' }}>
            <div className="flex-shrink-0 flex items-center px-3 border-r-2 border-gray-600 z-10 relative select-none" style={{ width: LABEL_W }}>
              <span className="text-xs font-bold text-gray-300 uppercase tracking-widest">Fase</span>
              <div className="absolute right-0 top-0 bottom-0 w-2 cursor-col-resize z-20 flex items-center justify-center group"
                onMouseDown={e => {
                  e.preventDefault()
                  const startX = e.clientX, startW = labelW
                  const onMove = ev => setLabelW(Math.max(80, Math.min(400, startW + ev.clientX - startX)))
                  const onUp = () => { document.removeEventListener('mousemove', onMove); document.removeEventListener('mouseup', onUp) }
                  document.addEventListener('mousemove', onMove)
                  document.addEventListener('mouseup', onUp)
                }}>
                <div className="w-0.5 h-4 bg-gray-500 group-hover:bg-orange-400 rounded-full" />
              </div>
            </div>
            <div className="relative flex-1 overflow-hidden">
              {mesiLabels.map((m, i) => (
                <div key={i} className="absolute inset-y-0 flex items-center overflow-hidden border-r border-gray-600"
                  style={{ left: `${m.pct}%`, width: `${m.widthPct}%` }}>
                  <span className="text-xs font-bold text-white px-2 truncate uppercase tracking-wider">{m.label}</span>
                </div>
              ))}
              <div className="absolute top-0 bottom-0 z-10" style={{ left: `${todayPct ?? 0}%`, display: todayPct == null ? 'none' : undefined, width: 2, background: '#1C1C1C' }} />
            </div>
            {/* Spacer uguale alla colonna % del corpo — mantiene allineamento */}
            <div className="flex-shrink-0 w-14" style={{ background: '#1e293b' }} />
          </div>

          {/* ── RIGA 2: SETTIMANE / GIORNI ───────────────────────────────── */}
          <div className="sticky z-30 border-b-2 border-gray-300 h-7 flex" style={{ background: '#f1f5f9', top: 32 }}>
            <div className="flex-shrink-0 border-r-2 border-gray-300" style={{ width: LABEL_W, background: '#f1f5f9' }} />
            <div ref={ganttAreaRef} className="relative flex-1 overflow-hidden">
              {zoomEff === 'giorni'
                ? giorniLabels.map((g, i) => (
                  <div key={i}
                    className={`absolute inset-y-0 flex items-center justify-center
                      ${g.isMonday ? 'border-l-2 border-gray-400' : 'border-l border-gray-200'}
                      ${g.isWeekend ? 'bg-gray-100' : ''}`}
                    style={{ left: `${g.pct}%`, width: `${100/totalDays}%` }}>
                    <span className={`font-semibold leading-none select-none
                      ${g.isWeekend ? 'text-gray-400' : 'text-gray-600'}`}
                      style={{ fontSize: 10 }}>
                      {g.label}
                    </span>
                  </div>
                ))
                : settimaneLabels.map((s, i) => (
                  <div key={i}
                    className={`absolute inset-y-0 flex items-center overflow-hidden
                      ${s.isNewMonth ? 'border-l-2 border-gray-500' : 'border-l border-gray-300'}`}
                    style={{ left: `${s.pct}%`, width: `${s.widthPct}%` }}>
                    <span className="font-medium text-gray-600 px-1.5 truncate" style={{ fontSize: 11 }}>
                      {zoomEff === 'mesi' ? s.shortLabel : s.fullLabel}
                    </span>
                  </div>
                ))
              }
              <div className="absolute top-0 bottom-0 z-10" style={{ left: `${todayPct ?? 0}%`, display: todayPct == null ? 'none' : undefined, width: 2, background: '#1C1C1C' }}>
                <div className="absolute top-0.5 left-1 font-bold whitespace-nowrap" style={{ fontSize: 9, color: '#1C1C1C' }}>oggi</div>
              </div>
            </div>
            {/* Spacer uguale alla colonna % del corpo */}
            <div className="flex-shrink-0 w-14 border-l border-gray-200" style={{ background: '#f1f5f9' }} />
          </div>

          {/* ── RIGHE FASI ───────────────────────────────────────────────── */}
          <div ref={rowsContainerRef} className="relative">
          {/* Linea drop indicator durante sort verticale */}
          {sortOverIndex !== null && (
            <div className="absolute left-0 right-0 z-40 pointer-events-none"
              style={{ top: sortOverIndex * ROW_H, height: 2, background: '#3b82f6', boxShadow: '0 0 4px #3b82f6' }} />
          )}
          {fasi.map((f, _fi) => {
            // Usa dragPreview se disponibile per posizione live
            const preview = dragPreview[f.id]
            const dataInizio = preview?.data_inizio || f.data_inizio
            const dataFine   = preview?.data_fine_prevista || f.data_fine_prevista || f.data_fine_reale
            const startPct = toPercent(dataInizio)
            const endPct   = toPercent(dataFine)
            const width    = startPct !== null && endPct !== null ? Math.max(endPct - startPct, 0.8) : null
            const statoInfo = STATO_FASE[f.stato] || STATO_FASE.pianificata
            const sal = f.sal_id ? salMap[f.sal_id] : null
            const isSelected = tooltipFase?.id === f.id
            const isDragging = dragState?.faseId === f.id
            const isSorting = sortDrag?.faseId === f.id

            return (
              <div key={f.id}
                className={`relative flex items-center border-b border-gray-100 group cursor-pointer transition-colors ${isSelected ? 'bg-gray-50' : 'hover:bg-gray-50'}`}
                style={{ height: 48, opacity: isSorting ? 0.4 : 1 }}
                onClick={() => !isDragging && !isSorting && setTooltipFase(isSelected ? null : f)}>

                {/* Label sinistra */}
                <div style={{ width: LABEL_W, background: isSelected ? '#fff7ed' : undefined }}
                  className="flex-shrink-0 px-2 flex items-center gap-1.5 overflow-hidden border-r-2 border-gray-200">
                  {canWrite && (
                    <GripVertical size={13}
                      className="flex-shrink-0 text-gray-400 hover:text-gray-500 cursor-grab active:cursor-grabbing hidden group-hover:block"
                      onMouseDown={e => {
                        e.stopPropagation(); e.preventDefault()
                        const rowIndex = fasiRef.current.findIndex(f2 => f2.id === f.id)
                        sortRef.current = { faseId: f.id, startIndex: rowIndex }
                        sortOverRef.current = rowIndex
                        setSortDrag({ faseId: f.id })
                        document.body.style.userSelect = 'none'
                      }} />
                  )}
                  <div className="w-3 h-3 rounded-sm flex-shrink-0" style={{ background: f.colore || '#ccc' }} />
                  <div className="flex-1 min-w-0">
                    <p className="text-xs font-medium text-gray-800 leading-tight"
                      style={{ display:'-webkit-box', WebkitLineClamp:2, WebkitBoxOrient:'vertical', overflow:'hidden' }}>
                      {f.nome}
                    </p>
                  </div>
                  {canWrite && (
                    <button onClick={e => { e.stopPropagation(); onEdit(f) }}
                      className="hidden group-hover:block ml-auto text-gray-400 hover:text-steelex-orange flex-shrink-0">
                      <Edit2 size={11} />
                    </button>
                  )}
                </div>

                {/* Area Gantt */}
                <div className="flex-1 relative h-full overflow-hidden">
                  {/* 1. Bande weekend (sotto tutto) */}
                  {zoomEff === 'giorni' && giorniLabels.filter(g => g.isWeekend).map((g, i) => (
                    <div key={i} className="absolute top-0 bottom-0"
                      style={{ left:`${g.pct}%`, width:`${100/totalDays}%`, background:'rgba(28,28,28,0.06)' }} />
                  ))}
                  {/* 2. Linee griglia: settimanali più spesse, giornaliere sottili */}
                  {zoomEff === 'giorni'
                    ? giorniLabels.map((g, i) => (
                      <div key={i} className="absolute top-0 bottom-0"
                        style={{ left:`${g.pct}%`, width: g.isMonday ? 1.5 : 1, background: g.isMonday ? '#94a3b8' : '#e2e8f0' }} />
                    ))
                    : gridLines.map((g, i) => (
                      <div key={i} className="absolute top-0 bottom-0"
                        style={{ left:`${g.pct}%`, width: g.isNewMonth ? 2 : 1, background: g.isNewMonth ? '#64748b' : '#cbd5e1' }} />
                    ))
                  }
                  {/* 3. Linea oggi — arancione piena */}
                  <div className="absolute top-0 bottom-0 z-10"
                    style={{ left:`${todayPct ?? 0}%`, display: todayPct == null ? 'none' : undefined, width:2, background:'#1C1C1C' }} />

                  {/* Barra fase con drag & resize */}
                  {width !== null && startPct !== null && (
                    <div className={`absolute top-2.5 h-7 rounded-md flex items-center shadow-sm select-none
                        ${isDragging ? 'ring-2 ring-white/60 opacity-90' : ''}
                        ${f.stato === 'in_corso' ? 'shimmer-bar' : ''}`}
                      style={{
                        left:`${startPct}%`, width:`${width}%`,
                        background: f.colore||'#ccc',
                        opacity: f.stato==='sospesa' ? 0.55 : 1,
                        cursor: canWrite ? (isDragging ? 'grabbing' : 'grab') : 'default',
                        zIndex: isDragging ? 20 : 5,
                        touchAction: canWrite ? 'none' : 'auto',
                      }}
                      onMouseDown={canWrite ? e => { e.stopPropagation(); startDrag(e, f, 'move') } : undefined}
                      onTouchStart={canWrite ? e => { e.stopPropagation(); startDrag(e, f, 'move') } : undefined}>

                      {/* Barra avanzamento */}
                      <div className="absolute inset-0 h-full bg-black/20 rounded-md" style={{ width:`${f.percentuale}%` }} />

                      {/* Handle ridimensiona sinistra */}
                      {canWrite && (
                        <div className="absolute left-0 top-0 bottom-0 w-3 rounded-l-md cursor-ew-resize z-10 hover:bg-white/30 active:bg-white/40"
                          style={{ touchAction: 'none' }}
                          onMouseDown={e => { e.stopPropagation(); startDrag(e, f, 'resize-l') }}
                          onTouchStart={e => { e.stopPropagation(); startDrag(e, f, 'resize-l') }} />
                      )}

                      {/* Label con date durante drag, altrimenti percentuale */}
                      <span className="absolute inset-0 flex items-center justify-center px-3 text-white text-xs font-bold drop-shadow pointer-events-none">
                        {isDragging
                          ? `${dayjs(dataInizio).format('D/M')}→${dayjs(dataFine).format('D/M')}`
                          : (width > 5 ? `${f.percentuale}%` : '')
                        }
                      </span>

                      {/* Handle ridimensiona destra */}
                      {canWrite && (
                        <div className="absolute right-0 top-0 bottom-0 w-3 rounded-r-md cursor-ew-resize z-10 hover:bg-white/30 active:bg-white/40"
                          style={{ touchAction: 'none' }}
                          onMouseDown={e => { e.stopPropagation(); startDrag(e, f, 'resize-r') }}
                          onTouchStart={e => { e.stopPropagation(); startDrag(e, f, 'resize-r') }} />
                      )}
                    </div>
                  )}

                  {/* Milestone SAL */}
                  {sal && sal.data && (() => {
                    const salPct = toPercent(sal.data)
                    return salPct !== null ? (
                      <div className="absolute top-0 bottom-0 flex flex-col items-center z-10" style={{ left:`${salPct}%` }}>
                        <div className="w-px h-full bg-blue-500 opacity-70" />
                        <div className="absolute top-1 w-3 h-3 bg-blue-500 rotate-45 -translate-x-1.5 rounded-sm"
                          title={`SAL #${sal.numero}: ${sal.titolo}`} />
                      </div>
                    ) : null
                  })()}
                </div>

                {/* % destra */}
                <div className="w-14 flex-shrink-0 px-1 text-right">
                  <span className={`text-xs px-1 py-0.5 rounded-full ${statoInfo.bg}`}>{f.percentuale}%</span>
                </div>
              </div>
            )
          })}
          </div>{/* fine rowsContainerRef */}

          {/* Legenda SAL */}
          {salList.filter(s => s.data).length > 0 && (
            <div className="px-4 py-2 bg-gray-50 border-t flex gap-4 flex-wrap">
              <span className="text-xs text-gray-400 font-medium">Milestone SAL:</span>
              {salList.filter(s => s.data).map(s => (
                <div key={s.id} className="flex items-center gap-1 text-xs text-blue-600">
                  <div className="w-2.5 h-2.5 bg-blue-500 rotate-45 rounded-sm" />
                  SAL #{s.numero} {fmtD(s.data)}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Legenda stati */}
      <div className="px-4 py-2 border-t flex gap-3 flex-wrap">
        {Object.entries(STATO_FASE).map(([k,v]) => (
          <div key={k} className="flex items-center gap-1 text-xs text-gray-500">
            <div className="w-3 h-3 rounded-sm" style={{ background: v.color }} />
            {v.label}
          </div>
        ))}
      </div>
    </div>
  )
}


/* ─── VISTA LISTA — card singola con swipe-to-delete ─── */
function FaseCard({ f, sal, canWrite, onEdit, onDelete, onUpdate, onSelect, selezionato, modalitaSelect, onToggleCliente }) {
  const oggi = dayjs()
  const statoInfo = STATO_FASE[f.stato] || STATO_FASE.pianificata
  const ritardo = f.data_fine_prevista && dayjs(f.data_fine_prevista).isBefore(oggi) && f.percentuale < 100
  const touchStartX = useRef(0)
  const [swiped, setSwiped] = useState(false)

  const handleTouchStart = (e) => { touchStartX.current = e.touches[0].clientX }
  const handleTouchEnd = (e) => {
    const dx = e.changedTouches[0].clientX - touchStartX.current
    if (dx < -55) setSwiped(true)
    else if (dx > 20) setSwiped(false)
  }

  return (
    <div className="relative overflow-hidden rounded-2xl" style={{ background: '#ef4444' }}>
      {/* Pannello elimina (rivelato dallo swipe) */}
      <div className="absolute right-0 top-0 bottom-0 w-20 flex items-center justify-center">
        <button
          onClick={() => onDelete(f.id)}
          className="flex flex-col items-center text-white gap-1"
        >
          <Trash2 size={20} />
          <span className="text-xs font-medium">Elimina</span>
        </button>
      </div>

      {/* Card principale */}
      <div
        className={`bg-white rounded-2xl space-y-2 select-none p-4 transition-transform duration-200 ${swiped ? '-translate-x-20' : 'translate-x-0'} ${selezionato ? 'ring-2 ring-steelex-orange' : ''}`}
        onTouchStart={handleTouchStart}
        onTouchEnd={handleTouchEnd}
        onClick={() => { if (modalitaSelect) onSelect(f.id) }}
      >
        <div className="flex items-start justify-between gap-2">
          {/* Checkbox selezione multipla */}
          {modalitaSelect && canWrite && (
            <input type="checkbox" checked={!!selezionato} onChange={() => onSelect(f.id)}
              className="w-5 h-5 accent-steelex-orange flex-shrink-0 mt-0.5" onClick={e => e.stopPropagation()} />
          )}

          <div className="flex items-center gap-2 flex-1 min-w-0">
            <div className="w-4 h-4 rounded-sm flex-shrink-0 mt-0.5" style={{ background: f.colore || '#ccc' }} />
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-1.5">
                <p className="font-semibold text-gray-900 truncate">{f.nome}</p>
                {canWrite && (
                  <button
                    onClick={e => { e.stopPropagation(); onToggleCliente(f.id, !f.visibile_cliente) }}
                    title={f.visibile_cliente ? 'Visibile al cliente — clicca per nascondere' : 'Nascosto al cliente — clicca per condividere'}
                    className={`flex-shrink-0 p-0.5 rounded transition-colors ${f.visibile_cliente ? 'text-blue-500 hover:text-blue-700' : 'text-gray-400 hover:text-blue-400'}`}
                  >
                    {f.visibile_cliente ? <Eye size={14} /> : <EyeOff size={14} />}
                  </button>
                )}
              </div>
              <p className="text-xs text-gray-400">{f.categoria} {sal ? `• SAL #${sal.numero}` : ''}{f.artigiano_nome ? ` • 👷 ${f.artigiano_nome}` : ''}</p>
            </div>
          </div>

          <div className="flex items-center gap-1 flex-shrink-0">
            <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${statoInfo.bg}`}>{statoInfo.label}</span>
            {canWrite && !modalitaSelect && (
              <>
                <button
                  onClick={e => { e.stopPropagation(); onEdit(f) }}
                  className="p-1.5 text-gray-400 hover:text-steelex-orange hover:bg-gray-50 rounded-lg transition-colors"
                >
                  <Edit2 size={15} />
                </button>
                <button
                  onClick={e => { e.stopPropagation(); onDelete(f.id) }}
                  className="p-1.5 text-gray-400 hover:text-red-500 hover:bg-red-50 rounded-lg transition-colors"
                >
                  <Trash2 size={15} />
                </button>
              </>
            )}
          </div>
        </div>

        {/* Barra avanzamento */}
        <div className="space-y-1">
          <div className="flex justify-between text-xs text-gray-500">
            <span>{fmtD(f.data_inizio)} → {fmtD(f.data_fine_prevista)}</span>
            <span className={`font-medium ${ritardo ? 'text-red-500' : 'text-steelex-orange'}`}>{f.percentuale}%</span>
          </div>
          <div className="w-full bg-gray-100 rounded-full h-2">
            <div className="h-2 rounded-full transition-all" style={{ width: `${f.percentuale}%`, background: f.colore || '#1C1C1C' }} />
          </div>
          {ritardo && <p className="text-xs text-red-500">⚠️ In ritardo di {oggi.diff(dayjs(f.data_fine_prevista), 'day')} giorni</p>}
        </div>

        {/* Aggiorna % rapido */}
        {canWrite && !modalitaSelect && f.percentuale < 100 && (
          <div className="flex gap-1 flex-wrap">
            {[25, 50, 75, 100].filter(p => p > f.percentuale).map(p => (
              <button key={p}
                onClick={e => { e.stopPropagation(); onUpdate(f.id, { percentuale: p }) }}
                className="text-xs px-2 py-1 bg-gray-100 hover:bg-steelex-orange hover:text-white rounded-lg transition-colors">
                → {p}%
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/* ─── VISTA LISTA ─── */
function ListaFasi({ fasi, salList, canWrite, onEdit, onDelete, onDeleteMultiple, onUpdate, onToggleCliente }) {
  const salMap = Object.fromEntries(salList.map(s => [s.id, s]))
  const [modalitaSelect, setModalitaSelect] = useState(false)
  const [selezionati, setSelezionati] = useState(new Set())

  const toggleSelect = (id) => {
    setSelezionati(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id); else next.add(id)
      return next
    })
  }
  const eliminaSelezionati = () => {
    const ids = Array.from(selezionati)
    onDeleteMultiple(ids)
    setSelezionati(new Set())
    setModalitaSelect(false)
  }

  return (
    <div className="space-y-2">
      {/* Toolbar selezione multipla */}
      {canWrite && (
        <div className="flex items-center justify-between">
          {modalitaSelect ? (
            <>
              <p className="text-sm text-gray-600 font-medium">
                {selezionati.size > 0 ? `${selezionati.size} selezionate` : 'Tocca per selezionare'}
              </p>
              <div className="flex gap-2">
                {selezionati.size > 0 && (
                  <button onClick={eliminaSelezionati}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-red-500 text-white rounded-xl text-sm font-medium">
                    <Trash2 size={14} /> Elimina ({selezionati.size})
                  </button>
                )}
                <button onClick={() => { setModalitaSelect(false); setSelezionati(new Set()) }}
                  className="px-3 py-1.5 bg-gray-100 text-gray-600 rounded-xl text-sm font-medium">
                  Annulla
                </button>
              </div>
            </>
          ) : (
            <div className="flex items-center gap-2 ml-auto">
              <p className="text-xs text-gray-400 hidden sm:block">← Scorri per eliminare</p>
              <button onClick={() => setModalitaSelect(true)}
                className="flex items-center gap-1.5 px-3 py-1.5 bg-gray-100 text-gray-600 rounded-xl text-sm font-medium hover:bg-gray-200 transition-colors">
                <Users size={13} /> Seleziona
              </button>
            </div>
          )}
        </div>
      )}

      {fasi.map(f => (
        <FaseCard
          key={f.id}
          f={f}
          sal={f.sal_id ? salMap[f.sal_id] : null}
          canWrite={canWrite}
          onEdit={onEdit}
          onDelete={onDelete}
          onUpdate={onUpdate}
          onToggleCliente={onToggleCliente}
          onSelect={toggleSelect}
          selezionato={selezionati.has(f.id)}
          modalitaSelect={modalitaSelect}
        />
      ))}
    </div>
  )
}
