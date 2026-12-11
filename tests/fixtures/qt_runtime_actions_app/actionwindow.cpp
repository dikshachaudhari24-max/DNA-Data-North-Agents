#include "actionwindow.h"
#include <QComboBox>
#include <QLabel>
#include <QLineEdit>
#include <QMouseEvent>
#include <QPushButton>
#include <QSpinBox>
#include <QTableWidget>
#include <QVBoxLayout>

class DoubleActionButton : public QPushButton {
public:
    DoubleActionButton(QLabel *status, QWidget *parent) : QPushButton("Double", parent), status_(status) {}
protected:
    void mouseDoubleClickEvent(QMouseEvent *event) override {
        status_->setText("double-clicked");
        QPushButton::mouseDoubleClickEvent(event);
    }
private:
    QLabel *status_;
};

ActionWindow::ActionWindow() : status(new QLabel("Ready", this)), entry(new QLineEdit(this)),
    toggle(new QPushButton("Toggle", this)), doubleButton(new DoubleActionButton(status, this)),
    choice(new QComboBox(this)), table(new QTableWidget(1, 1, this)), number(new QSpinBox(this)) {
    entry->setObjectName("entry");
    toggle->setObjectName("toggle"); toggle->setCheckable(true);
    doubleButton->setObjectName("doubleButton");
    choice->setObjectName("choice"); choice->addItems({"Alpha", "Beta"});
    table->setObjectName("table"); table->setItem(0, 0, new QTableWidgetItem("Cell"));
    number->setObjectName("number"); number->setValue(7);
    status->setObjectName("status");
    auto *layout = new QVBoxLayout(this);
    layout->addWidget(entry); layout->addWidget(toggle); layout->addWidget(doubleButton);
    layout->addWidget(choice); layout->addWidget(table); layout->addWidget(number); layout->addWidget(status);
    connect(entry, &QLineEdit::returnPressed, this, [this] { status->setText("submitted:" + entry->text()); });
}
